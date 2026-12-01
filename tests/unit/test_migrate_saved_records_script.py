"""Tests for the one-time command that migrates saved records' API v1 references."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from contextlib import contextmanager
from types import SimpleNamespace
from typing import TYPE_CHECKING
from uuid import UUID

import pytest

from policyengine_api.constants import REPO
from policyengine_api.services.v2.saved_record_migration.transformations import (
    closing_check,
)
from policyengine_api.services.v2.saved_record_migration.types import (
    MigrationOptions,
    MigrationRun,
    RowOutcome,
    SampleComparison,
    SavedRecordKind,
    SavedRecordResult,
)
from policyengine_api.services.v2.simulation_service.types import (
    SimulationServiceUnavailableError,
)
from scripts import migrate_saved_records_to_api_v2 as command

if TYPE_CHECKING:
    from collections.abc import Iterator
    from contextlib import AbstractContextManager

FIRST_USER = UUID("00000000-0000-0000-0000-00000000d411")
SECOND_USER = UUID("00000000-0000-0000-0000-00000000d412")
SAVED_ROW = UUID("00000000-0000-0000-0000-00000000d413")
# The settings API v1's simulation client reads, which a test's new process
# gets only as the test sets them.
SIMULATION_SETTINGS = frozenset(
    {
        "GATEWAY_AUTH_ISSUER",
        "GATEWAY_AUTH_AUDIENCE",
        "GATEWAY_AUTH_CLIENT_ID",
        "GATEWAY_AUTH_CLIENT_SECRET",
        "GATEWAY_AUTH_CLIENT_SECRET_RESOURCE",
        "GATEWAY_AUTH_REQUIRED",
        "SIM_ENTRYPOINT",
        "OLD_SIMULATION_GATEWAY_URL",
        "SIMULATION_ENTRYPOINT_URL",
    }
)


class FakeMigrator:
    """Record the options each run gets; leave ``remaining`` rows behind."""

    def __init__(self, remaining: set[UUID] | None = None) -> None:
        self.remaining = remaining or set()
        self.options: list[MigrationOptions] = []
        self.samples: list[tuple[int, tuple[str, ...]]] = []

    def compare_sample(
        self, *, size: int, country_ids: tuple[str, ...]
    ) -> SampleComparison:
        self.samples.append((size, country_ids))
        return SampleComparison(size=size, country_ids=country_ids, comparisons=())

    def migrate(self, options: MigrationOptions) -> MigrationRun:
        self.options.append(options)
        migrated_reform = SavedRecordResult(
            kind=SavedRecordKind.SAVED_REFORM,
            row_id=SAVED_ROW,
            country_id="us",
            legacy_id=12,
            outcome=RowOutcome.MIGRATED,
        )
        results = tuple(
            result for result in (migrated_reform,) if result.kind in options.kinds
        )
        remaining = {kind: set() for kind in SavedRecordKind}
        remaining[SavedRecordKind.SAVED_HOUSEHOLD] = self.remaining
        return MigrationRun(
            options=options,
            policyengine_version="6.20.0",
            results=results,
            closing_check=closing_check(remaining, results),
        )


class RecordingFactory:
    """Build ``migrator``, recording whether each build was for a dry run.

    ``report_submissions`` records whether each build was asked for the
    simulation service's report client.
    """

    def __init__(self, migrator: FakeMigrator) -> None:
        self.migrator = migrator
        self.dry_runs: list[bool] = []
        self.report_submissions: list[bool] = []

    @contextmanager
    def __call__(
        self, *, dry_run: bool, submits_reports: bool
    ) -> Iterator[FakeMigrator]:
        self.dry_runs.append(dry_run)
        self.report_submissions.append(submits_reports)
        yield self.migrator


def _run(arguments: list[str], factory: RecordingFactory) -> int:
    return command.main(arguments, migrator_factory=factory)


def test_a_dry_run_reads_only_and_prints_the_document(capsys) -> None:
    factory = RecordingFactory(FakeMigrator())

    exit_code = _run(["--dry-run"], factory)

    assert exit_code == 0
    assert factory.dry_runs == [True]
    (options,) = factory.migrator.options
    assert options == MigrationOptions(apply=False)
    document = json.loads(capsys.readouterr().out)
    assert document["mode"] == "dry_run"
    assert document["rows"][0]["row_id"] == str(SAVED_ROW)


def test_without_dry_run_it_migrates_with_the_flags_options(capsys) -> None:
    factory = RecordingFactory(FakeMigrator())

    exit_code = _run(
        [
            "--drop-missing-parameters",
            "--country",
            "us",
            "--limit",
            "25",
            "--user-id",
            str(FIRST_USER),
            "--user-id",
            str(SECOND_USER),
        ],
        factory,
    )

    assert exit_code == 0
    assert factory.dry_runs == [False]
    assert factory.migrator.options == [
        MigrationOptions(
            apply=True,
            drop_missing_parameters=True,
            country_ids=("us",),
            limit=25,
            user_ids=(FIRST_USER, SECOND_USER),
        )
    ]
    assert json.loads(capsys.readouterr().out)["mode"] == "migrate"


def test_both_countries_are_migrated_unless_one_is_named() -> None:
    factory = RecordingFactory(FakeMigrator())

    _run(["--country", "uk", "--country", "us", "--country", "uk"], factory)

    assert factory.migrator.options[0].country_ids == ("uk", "us")


def test_kinds_named_are_migrated_in_the_order_rows_are_taken() -> None:
    factory = RecordingFactory(FakeMigrator())

    _run(["--kind", "saved_household", "--kind", "saved_reform"], factory)

    assert factory.migrator.options[0].kinds == (
        SavedRecordKind.SAVED_REFORM,
        SavedRecordKind.SAVED_HOUSEHOLD,
    )


def test_every_kind_is_migrated_unless_one_is_named() -> None:
    factory = RecordingFactory(FakeMigrator())

    _run([], factory)

    assert factory.migrator.options[0].kinds == tuple(SavedRecordKind)


def test_rows_left_behind_make_the_command_exit_1(capsys) -> None:
    factory = RecordingFactory(FakeMigrator(remaining={SAVED_ROW}))

    exit_code = _run([], factory)

    assert exit_code == 1
    document = json.loads(capsys.readouterr().out)
    assert document["closing_check"]["passed"] is False


@pytest.mark.parametrize(
    "arguments",
    [
        ["--limit", "0"],
        ["--limit", "many"],
        ["--country", "ca"],
        ["--user-id", "not-a-uuid"],
        ["--kind", "saved_policy"],
        ["--apply"],
    ],
)
def test_bad_arguments_exit_2_without_building_a_migrator(arguments) -> None:
    factory = RecordingFactory(FakeMigrator())

    with pytest.raises(SystemExit) as stopped:
        _run(arguments, factory)

    assert stopped.value.code == 2
    assert factory.dry_runs == []


def test_a_sample_comparison_reads_only_and_migrates_nothing(capsys) -> None:
    factory = RecordingFactory(FakeMigrator())

    exit_code = _run(["--compare-sample", "20", "--country", "us"], factory)

    assert exit_code == 0
    assert factory.dry_runs == [True]
    assert factory.migrator.samples == [(20, ("us",))]
    assert factory.migrator.options == []
    document = json.loads(capsys.readouterr().out)
    assert (document["mode"], document["sample_size"]) == ("compare_sample", 20)


@pytest.mark.parametrize(
    "arguments",
    [
        ["--compare-sample", "0"],
        ["--compare-sample", "5", "--dry-run"],
        ["--compare-sample", "5", "--drop-missing-parameters"],
        ["--compare-sample", "5", "--limit", "3"],
        ["--compare-sample", "5", "--user-id", str(FIRST_USER)],
        ["--compare-sample", "5", "--kind", "saved_report"],
    ],
)
def test_a_sample_comparison_takes_no_migration_flag(arguments) -> None:
    factory = RecordingFactory(FakeMigrator())

    with pytest.raises(SystemExit) as stopped:
        _run(arguments, factory)

    assert stopped.value.code == 2
    assert factory.dry_runs == []


@pytest.mark.parametrize(
    ("arguments", "submits_reports"),
    [
        ([], True),
        (["--kind", "saved_report"], True),
        (["--kind", "saved_reform", "--kind", "saved_household"], False),
        (["--dry-run"], False),
        (["--compare-sample", "5"], False),
    ],
)
def test_only_a_run_that_migrates_saved_reports_builds_the_report_client(
    arguments: list[str],
    submits_reports: bool,  # noqa: FBT001  # pytest passes parameters positionally
) -> None:
    factory = RecordingFactory(FakeMigrator())

    _run(arguments, factory)

    assert factory.report_submissions == [submits_reports]


def test_a_run_without_the_simulation_service_stops_before_connecting(
    monkeypatch,
) -> None:
    monkeypatch.delenv("SIMULATION_ENTRYPOINT_URL", raising=False)
    monkeypatch.delenv("V2_RUNTIME_DATABASE_URL", raising=False)
    monkeypatch.delenv("POLICYENGINE_DB_READONLY_PASSWORD", raising=False)
    monkeypatch.setenv("SIM_ENTRYPOINT", "old_gateway_direct")
    monkeypatch.setenv("OLD_SIMULATION_GATEWAY_URL", "https://old.example.test")

    building = command._migrator_from_environment(dry_run=False, submits_reports=True)

    with pytest.raises(SimulationServiceUnavailableError, match="not configured"):
        building.__enter__()


def _run_in_a_new_process(code: str, **environment: str) -> subprocess.CompletedProcess:
    inherited = {
        name: value
        for name, value in os.environ.items()
        if name not in SIMULATION_SETTINGS
    }
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
        env={**inherited, **environment},
    )


def test_the_report_clients_log_records_leave_the_document_alone_on_stdout() -> None:
    """Loading API v1's simulation client builds its logging runtime.

    That runtime writes log records to the standard output it finds when it
    is built, where the command prints its JSON document.
    """
    result = _run_in_a_new_process(
        "import logging\n"
        "from scripts import migrate_saved_records_to_api_v2 as command\n"
        "command._report_submitter_from_environment().close()\n"
        "logging.getLogger('migration').warning('a record after loading')\n"
        "print('the document')\n",
        SIM_ENTRYPOINT="cloud_run_simulation_entrypoint",
        SIMULATION_ENTRYPOINT_URL="https://simulation.example.test",
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == "the document\n"
    assert "a record after loading" in result.stderr


@pytest.mark.parametrize(
    "selected_entrypoint", [{}, {"SIM_ENTRYPOINT": "old_gateway_direct"}]
)
def test_the_report_client_without_its_entrypoint_settings_is_not_loaded(
    selected_entrypoint: dict[str, str],
) -> None:
    with pytest.raises(command.MissingSettingError) as missing:
        command.check_simulation_client_settings(
            {
                "SIMULATION_ENTRYPOINT_URL": "https://simulation.example.test",
                **selected_entrypoint,
            }
        )

    assert "SIM_ENTRYPOINT=cloud_run_simulation_entrypoint" in str(missing.value)
    assert "OLD_SIMULATION_GATEWAY_URL" in str(missing.value)


@pytest.mark.parametrize(
    "settings",
    [
        {
            "SIM_ENTRYPOINT": "cloud_run_simulation_entrypoint",
            "SIMULATION_ENTRYPOINT_URL": "https://simulation.example.test",
        },
        {
            "SIM_ENTRYPOINT": "old_gateway_direct",
            "OLD_SIMULATION_GATEWAY_URL": "https://old.example.test",
        },
    ],
)
def test_the_report_client_with_its_entrypoint_settings_may_be_loaded(
    settings: dict[str, str],
) -> None:
    assert command.check_simulation_client_settings(settings) is None


def test_the_report_client_without_required_gateway_credentials_names_them() -> None:
    result = _run_in_a_new_process(
        "from scripts import migrate_saved_records_to_api_v2 as command\n"
        "try:\n"
        "    command._report_submitter_from_environment()\n"
        "except command.MissingSettingError as error:\n"
        "    print(error)\n",
        SIM_ENTRYPOINT="cloud_run_simulation_entrypoint",
        SIMULATION_ENTRYPOINT_URL="https://simulation.example.test",
        GATEWAY_AUTH_REQUIRED="1",
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(
        "API v1's simulation client can't be loaded without its gateway credentials"
    )


class RecordedResources:
    """Record when the report client and each database's sessions open and close."""

    def __init__(self) -> None:
        self.events: list[str] = []

    def report_submitter(self) -> RecordedResources:
        self.events.append("report client built")
        return self

    def close(self) -> None:
        self.events.append("report client closed")

    @contextmanager
    def sessions(self, database: str) -> Iterator[str]:
        self.events.append(f"{database} opened")
        try:
            yield f"{database} sessions"
        finally:
            self.events.append(f"{database} closed")


@pytest.fixture
def recorded_resources(monkeypatch) -> RecordedResources:
    """Replace the report client and both databases' sessions with recorders."""
    # The command imports it only when it runs.
    import policyengine_api.data.v2.database as v2_database

    resources = RecordedResources()
    monkeypatch.setattr(
        command, "_report_submitter_from_environment", resources.report_submitter
    )
    monkeypatch.setattr(
        command,
        "load_v2_runtime_database_settings",
        lambda: SimpleNamespace(connection=SimpleNamespace(url="v2-url")),
    )
    monkeypatch.setenv("POLICYENGINE_DB_READONLY_PASSWORD", "reader-secret")
    monkeypatch.setattr(
        v2_database, "unpooled_v2_sessions", lambda url: resources.sessions("API v2")
    )
    monkeypatch.setattr(
        command, "unpooled_v1_sessions", lambda url: resources.sessions("API v1")
    )
    return resources


def test_a_run_closes_the_report_client_after_both_databases(
    recorded_resources: RecordedResources,
) -> None:
    with command._migrator_from_environment(
        dry_run=False, submits_reports=True
    ) as migrator:
        assert migrator._report_submitter is recorded_resources

    assert recorded_resources.events == [
        "report client built",
        "API v2 opened",
        "API v1 opened",
        "API v1 closed",
        "API v2 closed",
        "report client closed",
    ]


def test_a_run_that_cannot_read_its_settings_closes_the_report_client(
    recorded_resources: RecordedResources, monkeypatch
) -> None:
    monkeypatch.delenv("POLICYENGINE_DB_READONLY_PASSWORD")

    with (
        pytest.raises(command.MissingSettingError),
        command._migrator_from_environment(dry_run=False, submits_reports=True),
    ):
        pass

    assert recorded_resources.events == [
        "report client built",
        "report client closed",
    ]


def _fail_while_running(building: AbstractContextManager[object]) -> None:
    with building:
        msg = "the run failed"
        raise RuntimeError(msg)


def test_a_run_that_fails_closes_both_databases_and_the_report_client(
    recorded_resources: RecordedResources,
) -> None:
    with pytest.raises(RuntimeError, match="the run failed"):
        _fail_while_running(
            command._migrator_from_environment(dry_run=False, submits_reports=True)
        )

    assert recorded_resources.events[-3:] == [
        "API v1 closed",
        "API v2 closed",
        "report client closed",
    ]


def test_v1_is_read_as_the_read_only_role_through_the_proxy() -> None:
    url = command.v1_read_only_database_url(
        {"POLICYENGINE_DB_READONLY_PASSWORD": "reader-secret"}
    )

    assert (url.drivername, url.username, url.host, url.port, url.database) == (
        "mysql+pymysql",
        "policyengine_schema_reader",
        "127.0.0.1",
        3307,
        "policyengine",
    )
    assert url.password == "reader-secret"
    assert "reader-secret" not in str(url)


def test_the_proxy_port_can_be_given() -> None:
    url = command.v1_read_only_database_url(
        {
            "POLICYENGINE_DB_READONLY_PASSWORD": "reader-secret",
            "POLICYENGINE_DB_PROXY_PORT": "3310",
        }
    )

    assert url.port == 3310


def test_v1_without_the_read_only_password_is_refused() -> None:
    with pytest.raises(command.MissingSettingError, match="READONLY_PASSWORD"):
        command.v1_read_only_database_url({})


def test_loading_the_command_leaves_the_observability_runtime_unbuilt() -> None:
    """The command and what its factory loads mustn't build the runtime.

    Importing ``policyengine_api.observability`` builds the process-wide
    runtime, which adds a root log handler and, with no OTLP endpoint, writes
    an ERROR record to the command's output.
    """
    import_check = (
        "import sys\n"
        "import scripts.migrate_saved_records_to_api_v2\n"
        "import policyengine_api.data.v2.database\n"
        "import policyengine_api.data.v1_sessions\n"
        "import policyengine_api.services.v2.saved_record_migration.database_session\n"
        "import policyengine_api.services.v2.saved_record_migration.services\n"
        "loaded = 'policyengine_api.observability' in sys.modules\n"
        "assert not loaded, 'the observability runtime was imported'\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", import_check],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
