#!/usr/bin/env python3
"""Give saved records that hold only an API v1 reference their API v2 records.

The one-time migration (D4 · 1). Usage::

    migrate_saved_records_to_api_v2.py [--dry-run]
        [--drop-missing-parameters] [--kind KIND ...] [--country us|uk ...]
        [--limit N] [--user-id UUID ...]
    migrate_saved_records_to_api_v2.py --compare-sample N [--country us|uk ...]

It reads every saved reform, saved household, saved report and saved
simulation that holds an API v1 reference and no API v2 reference, oldest
first, and gives saved reforms and saved reports the API v2 record that API
v1 reference stands for: a saved reform its API v1 policy's copy, split into
a policy and a dynamic, with a saved dynamic of the same name when the API v1
policy sets model assumptions; a saved report the report the simulation
service finds or creates for the API v1 report's definition. Saved
households and saved reports of one household are only listed: their owners
enter the household again. Saved simulations are only listed too. Each
migrated row keeps its API v1 reference; a saved report drops it when an
update names another API v2 report for it. Saved reports include team
reports, user-report associations with no user. Running it again picks up what is left.

- ``--dry-run`` reads both databases and writes nothing; it calls no other
  service.
- A row whose policies set a parameter the running catalog lacks is left
  and listed. ``--drop-missing-parameters`` (the last run, E1 · 4) migrates
  it from the parameters that still exist and lists those it dropped; a row
  whose every parameter is missing is still left and listed.
- ``--kind`` keeps the run to those kinds of saved record (``saved_reform``,
  ``saved_household``, ``saved_report``, ``saved_simulation``; all without
  it), ``--country`` to one country (both without it), ``--limit`` to the
  oldest N rows of each kind, and ``--user-id`` to those owners' rows, so
  never to a team report. The closing check covers the same rows.
- ``--compare-sample N`` migrates nothing: it prints API v1's stored
  budgetary impact next to the newest successful run's for up to N
  migrated economy reports, starts no run and exits 0.

It prints one JSON document: counts of each kind's rows by outcome, every
row's result (the API v2 ID it now holds, or why not), and the closing
check, which counts the rows still holding only an API v1 reference by why.
It exits 0 when the check passes (nothing failed, and nothing is left but
rows with missing parameters and rows that are only listed), 1 when it
doesn't, and 2 for bad arguments.

Run it from a checkout of the commit deployed in that environment, since
copies bind to the running .py version's catalog. It connects as the
deployed API v1 does:

- the API v2 database as the runtime role: ``V2_RUNTIME_DATABASE_URL`` (or
  ``V2_RUNTIME_DATABASE_URL_SECRET_RESOURCE``), ``V2_SUPABASE_PROJECT_REF``
  and ``V2_SUPABASE_ENVIRONMENT``; a dry run's transactions are read only;
- API v1's database read only, as ``policyengine_schema_reader`` through
  the Cloud SQL Auth Proxy on 127.0.0.1 (``POLICYENGINE_DB_READONLY_PASSWORD``,
  and ``POLICYENGINE_DB_PROXY_PORT``, 3307 without it);
- for a run that migrates saved reports, the Cloud Run simulation service at
  ``SIMULATION_ENTRYPOINT_URL`` with the gateway credentials
  (``GATEWAY_AUTH_ISSUER``, ``GATEWAY_AUTH_AUDIENCE``,
  ``GATEWAY_AUTH_CLIENT_ID`` and ``GATEWAY_AUTH_CLIENT_SECRET_RESOURCE``).
  Set ``GATEWAY_AUTH_REQUIRED=1``, as the deployed API v1 does, so missing
  credentials stop the run before it connects, rather than failing every
  saved report. API v1's simulation client also reads the v1 economy
  routes' setting when loaded, so set
  ``SIM_ENTRYPOINT=cloud_run_simulation_entrypoint`` too. Each region
  report is found or created through ``POST /reports/without-run``, which
  starts no run: app v3 starts a report's first run when it is opened.
  A dry run calls no other service.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from sqlalchemy.engine import URL

from policyengine_api.data.v1_sessions import unpooled_v1_sessions
from policyengine_api.data.v2.settings import load_v2_runtime_database_settings
from policyengine_api.libs.gateway_auth import GatewayAuthError
from policyengine_api.services.v2.saved_record_migration.transformations import (
    migration_document,
    sample_comparison_document,
)
from policyengine_api.services.v2.saved_record_migration.types import (
    MigrationOptions,
    SavedRecordKind,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence
    from contextlib import AbstractContextManager

    from policyengine_api.libs.simulation_reports_without_runs import (
        SimulationServiceReportSubmitter,
    )
    from policyengine_api.services.v2.saved_record_migration.types import (
        MigrationRun,
        SampleComparison,
    )

COUNTRIES = ("uk", "us")
V1_DATABASE_NAME = "policyengine"
V1_READ_ONLY_USER = "policyengine_schema_reader"
V1_PROXY_HOST = "127.0.0.1"
V1_PROXY_PORT = "POLICYENGINE_DB_PROXY_PORT"
DEFAULT_V1_PROXY_PORT = 3307
# The v1 economy routes' entrypoint setting, and the URL setting each of its
# values needs; unset, it selects the old gateway.
SIM_ENTRYPOINT = "SIM_ENTRYPOINT"
ENTRYPOINT_URL_SETTINGS = {
    "old_gateway_direct": "OLD_SIMULATION_GATEWAY_URL",
    "cloud_run_simulation_entrypoint": "SIMULATION_ENTRYPOINT_URL",
}
DEFAULT_SIM_ENTRYPOINT = "old_gateway_direct"


class MissingSettingError(RuntimeError):
    """A setting the command needs to connect is not set."""


class SavedRecordMigrator(Protocol):
    """The migration service operation this command calls."""

    def migrate(self, options: MigrationOptions) -> MigrationRun:
        """Migrate the rows ``options`` selects and check what is left."""
        ...

    def compare_sample(
        self, *, size: int, country_ids: tuple[str, ...]
    ) -> SampleComparison:
        """Put up to ``size`` migrated reports' run results next to API v1's."""
        ...


def v1_read_only_database_url(environ: Mapping[str, str]) -> URL:
    """Return the URL of API v1's database as its read-only role, through the proxy.

    Raise MissingSettingError without ``POLICYENGINE_DB_READONLY_PASSWORD``.
    """
    password = environ.get("POLICYENGINE_DB_READONLY_PASSWORD", "")
    if not password:
        msg = "POLICYENGINE_DB_READONLY_PASSWORD is required to read API v1's database"
        raise MissingSettingError(msg)
    return URL.create(
        drivername="mysql+pymysql",
        username=V1_READ_ONLY_USER,
        password=password,
        host=V1_PROXY_HOST,
        port=int(environ.get(V1_PROXY_PORT, "") or DEFAULT_V1_PROXY_PORT),
        database=V1_DATABASE_NAME,
    )


def check_simulation_client_settings(environ: Mapping[str, str]) -> None:
    """Refuse settings with which API v1's simulation client can't be loaded.

    Loading it builds the v1 economy routes' client, which needs the URL
    ``SIM_ENTRYPOINT`` selects: ``OLD_SIMULATION_GATEWAY_URL`` when it is
    unset or ``old_gateway_direct``. The command sends reports to
    ``SIMULATION_ENTRYPOINT_URL`` either way, so it asks for
    ``SIM_ENTRYPOINT=cloud_run_simulation_entrypoint``. Raise
    MissingSettingError when the selected URL is unset; an entrypoint it
    doesn't know, or a URL it can't take, is left for the client to refuse.
    """
    selected = environ.get(SIM_ENTRYPOINT) or DEFAULT_SIM_ENTRYPOINT
    url_setting = ENTRYPOINT_URL_SETTINGS.get(selected)
    if url_setting is not None and not environ.get(url_setting, "").strip():
        msg = (
            f"API v1's simulation client needs {url_setting} when "
            f"{SIM_ENTRYPOINT} selects {selected!r}; set "
            f"{SIM_ENTRYPOINT}=cloud_run_simulation_entrypoint with "
            "SIMULATION_ENTRYPOINT_URL, or OLD_SIMULATION_GATEWAY_URL"
        )
        raise MissingSettingError(msg)


def report_submitter_from_environment() -> SimulationServiceReportSubmitter:
    """Build the simulation service's report client from the deployed settings.

    ``rewrite_stored_policies.py paths`` builds its client here too. Loading
    API v1's simulation client builds API v1's logging runtime, which
    writes log records to the standard output it finds when it is built. It
    is loaded with standard output sent to standard error, so the command's
    JSON document is alone on standard output. Raise MissingSettingError
    when the v1 economy routes' entrypoint settings
    (``check_simulation_client_settings``) or required gateway credentials
    are missing, and SimulationServiceUnavailableError when
    ``SIMULATION_ENTRYPOINT_URL`` is missing or invalid.
    """
    check_simulation_client_settings(os.environ)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            from policyengine_api.libs.simulation_reports_without_runs import (
                SimulationServiceReportSubmitter,
            )
    except GatewayAuthError as error:
        msg = (
            "API v1's simulation client can't be loaded without its gateway "
            f"credentials: {error}"
        )
        raise MissingSettingError(msg) from error
    return SimulationServiceReportSubmitter.from_environment()


@contextlib.contextmanager
def _migrator_from_environment(
    *, dry_run: bool, submits_reports: bool
) -> Iterator[SavedRecordMigrator]:
    """Build the migration service on the deployed API v1's connections.

    A run that ``submits_reports`` builds the simulation service's report
    client first, so missing settings stop it before it connects to either
    database.
    """
    # These modules are imported only when the command runs, as they read the
    # database settings or need the connections.
    from policyengine_api.data.v2.database import (
        unpooled_v2_read_only_sessions,
        unpooled_v2_sessions,
    )
    from policyengine_api.services.v2.saved_record_migration.database_session import (
        SavedRecordMigrationDatabaseSession,
        V1RecordDatabaseSession,
    )
    from policyengine_api.services.v2.saved_record_migration.services import (
        V2SavedRecordMigrationService,
    )

    with contextlib.ExitStack() as resources:
        report_submitter = (
            resources.enter_context(
                contextlib.closing(report_submitter_from_environment())
            )
            if submits_reports
            else None
        )
        v2_url = load_v2_runtime_database_settings().connection.url
        v1_url = v1_read_only_database_url(os.environ)
        open_v2_sessions = (
            unpooled_v2_read_only_sessions if dry_run else unpooled_v2_sessions
        )
        v2_sessions = resources.enter_context(open_v2_sessions(v2_url))
        v1_sessions = resources.enter_context(unpooled_v1_sessions(v1_url))
        yield V2SavedRecordMigrationService(
            SavedRecordMigrationDatabaseSession(v2_sessions),
            V1RecordDatabaseSession(v1_sessions),
            report_submitter=report_submitter,
        )


def _positive_integer(text: str) -> int:
    try:
        value = int(text)
    except ValueError as error:
        msg = f"{text!r} is not a whole number"
        raise argparse.ArgumentTypeError(msg) from error
    if value < 1:
        msg = "the limit must be at least 1"
        raise argparse.ArgumentTypeError(msg)
    return value


def _user_id(text: str) -> UUID:
    try:
        return UUID(text)
    except ValueError as error:
        msg = f"{text!r} is not a user ID"
        raise argparse.ArgumentTypeError(msg) from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Give saved reforms and saved reports of a region that hold only an "
            "API v1 reference their API v2 records, list the other saved "
            "records, and check what is left."
        )
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read both databases and write nothing",
    )
    parser.add_argument(
        "--drop-missing-parameters",
        action="store_true",
        help=(
            "Migrate rows whose policies set parameters the running catalog "
            "lacks, from the parameters that still exist"
        ),
    )
    parser.add_argument(
        "--country",
        action="append",
        choices=COUNTRIES,
        dest="countries",
        help="Migrate this country's rows only; repeat for both (the default)",
    )
    parser.add_argument(
        "--limit",
        type=_positive_integer,
        help=(
            "Take at most this many rows of each kind, oldest first; rows left "
            "or only listed count again in the next run"
        ),
    )
    parser.add_argument(
        "--kind",
        action="append",
        choices=[kind.value for kind in SavedRecordKind],
        dest="kinds",
        help="Take this kind of saved record only; repeat for more (all without it)",
    )
    parser.add_argument(
        "--compare-sample",
        type=_positive_integer,
        metavar="N",
        help=(
            "Migrate nothing: print API v1's stored budgetary impact next to the "
            "newest successful run's for up to N migrated economy reports"
        ),
    )
    parser.add_argument(
        "--user-id",
        action="append",
        type=_user_id,
        dest="user_ids",
        help=(
            "Migrate this user's rows only, which no team report is; "
            "repeat for more users"
        ),
    )
    return parser


def _options(arguments: argparse.Namespace) -> MigrationOptions:
    return MigrationOptions(
        apply=not arguments.dry_run,
        drop_missing_parameters=arguments.drop_missing_parameters,
        country_ids=(
            COUNTRIES
            if arguments.countries is None
            else tuple(sorted(set(arguments.countries)))
        ),
        limit=arguments.limit,
        user_ids=None if arguments.user_ids is None else tuple(arguments.user_ids),
        kinds=(
            tuple(SavedRecordKind)
            if arguments.kinds is None
            else tuple(
                kind for kind in SavedRecordKind if kind.value in arguments.kinds
            )
        ),
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    migrator_factory: Callable[..., AbstractContextManager[SavedRecordMigrator]] = (
        _migrator_from_environment
    ),
) -> int:
    """Run the migration and print its document; return 0 when its check passes.

    A sample comparison reads only, prints its document and returns 0. Bad
    arguments exit 2 before anything connects. Any other failure, such
    as missing settings or an unreachable database, raises, so Python prints
    its traceback and exits with 1.
    """
    parser = _parser()
    arguments = parser.parse_args(argv)
    countries = (
        COUNTRIES
        if arguments.countries is None
        else tuple(sorted(set(arguments.countries)))
    )
    if arguments.compare_sample is not None:
        if (
            arguments.dry_run
            or arguments.drop_missing_parameters
            or arguments.limit is not None
            or arguments.user_ids is not None
            or arguments.kinds is not None
        ):
            parser.error("--compare-sample takes only --country")
        with migrator_factory(dry_run=True, submits_reports=False) as migrator:
            comparison = migrator.compare_sample(
                size=arguments.compare_sample, country_ids=countries
            )
        print(json.dumps(sample_comparison_document(comparison), indent=2))
        return 0
    options = _options(arguments)
    submits_reports = options.apply and SavedRecordKind.SAVED_REPORT in options.kinds
    with migrator_factory(
        dry_run=arguments.dry_run, submits_reports=submits_reports
    ) as migrator:
        run = migrator.migrate(options)
    print(json.dumps(migration_document(run), indent=2))
    return 0 if run.closing_check.passed else 1


if __name__ == "__main__":
    sys.exit(main())
