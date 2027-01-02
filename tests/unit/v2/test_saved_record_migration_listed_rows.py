"""Rows the saved-record migration only lists: households and reports of one.

The sessions stand in for both databases: a read the service makes of them
fails the test, except the report and simulation reads given here.
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
from uuid import UUID

import pytest

from policyengine_api.services.v2.saved_record_migration import services
from policyengine_api.services.v2.saved_record_migration.types import (
    FailureReason,
    MigrationOptions,
    PendingSavedRecord,
    RowOutcome,
    SavedRecordKind,
    V1ReportRecord,
    V1SimulationRecord,
)

ROW = UUID("00000000-0000-0000-0000-00000000d501")
OWNER = UUID("00000000-0000-0000-0000-00000000d502")
HOUSEHOLD = 501
REPORT = 301


class _NoReads:
    """A session that fails the test when anything is read or written."""

    def __getattr__(self, name: str) -> object:
        message = f"the run used the session: {name}"
        raise AssertionError(message)


class _Database:
    """Both databases' sessions, and whether a write transaction was opened."""

    def __init__(self) -> None:
        self.transactions = 0

    def read(self) -> object:
        return nullcontext(_NoReads())

    def transaction(self) -> object:
        self.transactions += 1
        return nullcontext(_NoReads())


class _Submitter:
    def find_or_create_report(self, definition: object) -> UUID:
        message = f"the run asked for a report: {definition}"
        raise AssertionError(message)


def _run(monkeypatch, record: PendingSavedRecord, *, apply: bool, submitter=None):
    database = _Database()
    service = services.V2SavedRecordMigrationService(
        database, database, report_submitter=submitter
    )
    monkeypatch.setattr(service, "_pending", lambda _options, **_limit: [record])
    return service.migrate(MigrationOptions(apply=apply)), database


def _record(kind: SavedRecordKind, legacy_id: int) -> PendingSavedRecord:
    return PendingSavedRecord(
        kind=kind, row_id=ROW, user_id=OWNER, country_id="us", legacy_id=legacy_id
    )


def _assert_only_listed(run, database: _Database, kind: SavedRecordKind) -> None:
    (result,) = run.results
    assert (result.outcome, result.api_v2_id) == (RowOutcome.NOT_MIGRATED, None)
    (remaining,) = [item for item in run.closing_check.remaining if item.kind is kind]
    assert remaining.not_migrated == 1
    assert run.closing_check.passed
    assert database.transactions == 0


@pytest.mark.parametrize("apply", [True, False])
def test_a_saved_household_is_listed_without_reading_it(monkeypatch, apply) -> None:
    record = _record(SavedRecordKind.SAVED_HOUSEHOLD, HOUSEHOLD)

    run, database = _run(monkeypatch, record, apply=apply, submitter=_Submitter())

    _assert_only_listed(run, database, SavedRecordKind.SAVED_HOUSEHOLD)


def _store_v1_report(
    monkeypatch,
    *,
    population_type: str,
    populations: tuple[str, str | None],
    year: str = "2026",
) -> None:
    """Make API v1's reads answer one report, its simulations numbered 11 and 12."""
    simulations = {
        number: V1SimulationRecord(
            simulation_id=number,
            country_id="us",
            population_type=population_type,
            population_id=population,
            policy_id=number,
        )
        for number, population in zip((11, 12), populations, strict=True)
        if population is not None
    }
    report = V1ReportRecord(
        country_id="us",
        report_id=REPORT,
        year=year,
        simulation_1_id=11,
        simulation_2_id=12 if 12 in simulations else None,
    )
    monkeypatch.setattr(services, "read_v1_report", lambda _session, **_keys: report)
    monkeypatch.setattr(
        services, "read_v1_simulations", lambda _session, **_keys: simulations
    )


@pytest.mark.parametrize("apply", [True, False])
@pytest.mark.parametrize("submitter", [None, _Submitter()])
@pytest.mark.parametrize("owner", [OWNER, None])
@pytest.mark.parametrize(
    ("populations", "year"),
    [
        pytest.param(("501", None), "2026", id="one simulation"),
        pytest.param(("501", "501"), "2026", id="a comparison"),
        pytest.param(("501", "502"), "2026", id="two households"),
        pytest.param(("household-1", "household-1"), "2026", id="a text ID"),
        pytest.param(("501", "501"), "next year", id="a text year"),
    ],
)
def test_a_saved_report_of_one_household_is_listed_before_anything_is_copied(  # noqa: PLR0913  # each part of a listed report
    monkeypatch, apply, submitter, owner, populations, year
) -> None:
    _store_v1_report(
        monkeypatch, population_type="household", populations=populations, year=year
    )
    record = replace(_record(SavedRecordKind.SAVED_REPORT, REPORT), user_id=owner)

    run, database = _run(monkeypatch, record, apply=apply, submitter=submitter)

    _assert_only_listed(run, database, SavedRecordKind.SAVED_REPORT)


def test_a_region_report_needs_the_simulation_service_before_its_year_is_read(
    monkeypatch,
) -> None:
    _store_v1_report(
        monkeypatch,
        population_type="geography",
        populations=("us", "us"),
        year="next year",
    )
    record = _record(SavedRecordKind.SAVED_REPORT, REPORT)

    run, database = _run(monkeypatch, record, apply=True)

    (result,) = run.results
    assert result.failure_reason is FailureReason.SIMULATION_SERVICE_UNAVAILABLE
    assert database.transactions == 0


def test_a_saved_report_is_never_pointed_at_a_report_of_one_household(
    monkeypatch,
) -> None:
    database = _Database()
    service = services.V2SavedRecordMigrationService(database, database)
    record = _record(SavedRecordKind.SAVED_REPORT, REPORT)
    found = services._result(  # the result a run keeps for its report
        record, RowOutcome.MIGRATED, api_v2_id=ROW
    )
    monkeypatch.setattr(service, "_pending", lambda _options, **_limit: [record])
    monkeypatch.setattr(service, "_report_of", lambda *_arguments: found)
    monkeypatch.setattr(
        services, "report_names_a_household", lambda _session, **_keys: True
    )

    run = service.migrate(MigrationOptions(apply=True))

    (result,) = run.results
    assert result.failure_reason is FailureReason.REPORT_REFUSED
    assert result.api_v2_id is None
