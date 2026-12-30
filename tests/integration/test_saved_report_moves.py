"""What a rewrite of stored policies does with saved reports on an old copy.

``scripts/rewrite_stored_policies.py paths`` gives a saved report
(``user_report_associations``) whose report has never been calculated the
report on the new copy. The design's targets are tested in
test_rewrite_stored_policies.py; these are the cases around them: a later .py
version, old copies no run replaces, the definitions a run can't send again,
household reports and household links, and the simulation service's or the
database's errors.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlmodel import col

from policyengine_api.data.v2.models import (
    LegacyPolicyMapping,
    Report,
    Simulation,
    UserReportUserHousehold,
)
from policyengine_api.utils import hash_object
from tests.integration.saved_report_rows import (
    NEXT_VERSION,
    SavedReportRows,
    add_saved_report,
    link_household,
    new_copy_id,
    publish_next_catalog,
    saved_report_columns,
    store_household_report,
    store_report_on,
    store_saved_reports,
)
from tests.integration.stored_old_path_rows import (
    SAVED_AND_REPORTED,
    StoredRows,
    add_dynamic,
    add_v1_policy,
    add_v2_policy,
    every_row,
    store_policies_under_old_paths,
)
from tests.integration.stored_policy_rewrite_runs import paths_runner
from tests.integration.stored_policy_rewrite_support import (
    FIRST_PERIOD,
    INCOME_ELASTICITY,
    MAIN_RATE,
    OLD_MAIN_RATE,
    StoredCatalog,
    emptied_v1_sessions,
    uk_catalog_in,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from sqlalchemy.orm import Session as OrmSession
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.conftest import ManagedV2Roles

    CommandRun = tuple[int, dict[str, Any]]
    StoredContent = dict[str, list[dict[str, Any]]]

# The API v1 ID of a policy whose copy's dynamic sets other values than it does.
OTHER_DYNAMIC_POLICY = 30
# The API v1 ID of a policy whose new copy has the values of an old copy that
# no API v1 policy names.
ANOTHER_POLICY_WITH_ITS_VALUES = 31


@pytest.fixture
def uk_catalog(v2_owner_sessions: sessionmaker[Session]) -> Iterator[StoredCatalog]:
    yield from uk_catalog_in(v2_owner_sessions)


@pytest.fixture
def policy_sessions(
    v1_sessions: sessionmaker[OrmSession],
) -> Iterator[sessionmaker[OrmSession]]:
    yield from emptied_v1_sessions(v1_sessions)


@pytest.fixture
def stored_rows(
    policy_sessions: sessionmaker[OrmSession],
    v2_owner_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
) -> StoredRows:
    """Store policies under old paths, with the rows that name them."""
    return store_policies_under_old_paths(
        policy_sessions, v2_owner_sessions, uk_catalog
    )


@pytest.fixture
def stored_content(
    policy_sessions: sessionmaker[OrmSession],
    managed_v2_roles: ManagedV2Roles,
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
) -> Callable[[], StoredContent]:
    """Return a function that reads every row of the tables policies touch."""
    runtime_sessions = v2_sessions_as_role(managed_v2_roles.runtime)
    return lambda: every_row(policy_sessions, runtime_sessions)


@pytest.fixture
def run_paths(
    capsys: pytest.CaptureFixture[str],
    policy_sessions: sessionmaker[OrmSession],
    managed_v2_roles: ManagedV2Roles,
    disposable_v2_database_url: str,
) -> Callable[..., CommandRun]:
    """Return a function that runs the command ``paths`` as API v1's runtime role."""
    return paths_runner(
        capsys, policy_sessions, disposable_v2_database_url, managed_v2_roles.runtime
    )


@pytest.fixture
def saved_reports(
    monkeypatch: pytest.MonkeyPatch,
    v2_owner_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    stored_rows: StoredRows,
) -> Iterator[SavedReportRows]:
    """Store saved reports on the shared old copy, and use the stand-in service."""
    yield from store_saved_reports(
        monkeypatch,
        v2_owner_sessions,
        uk_catalog,
        stored_rows.copies[SAVED_AND_REPORTED].policy_id,
    )


@pytest.fixture
def saved_on_a_copy_with_another_dynamic(
    policy_sessions: sessionmaker[OrmSession],
    v2_owner_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    saved_reports: SavedReportRows,
) -> UUID:
    """Store a saved report on the old copy of a policy with another dynamic.

    The API v1 policy sets an old National Insurance path and an elasticity.
    Its copy's policy sets the same rate under the old path, and its copy's
    dynamic another elasticity. Return the saved report's ID.
    """
    policy_json = {
        OLD_MAIN_RATE: {FIRST_PERIOD: 0.15},
        INCOME_ELASTICITY: {FIRST_PERIOD: -0.05},
    }
    with policy_sessions.begin() as session:
        add_v1_policy(session, OTHER_DYNAMIC_POLICY, policy_json)
    with v2_owner_sessions.begin() as session:
        policy_id = add_v2_policy(
            session, uk_catalog, {OLD_MAIN_RATE: {FIRST_PERIOD: 0.15}}
        )
        session.add(
            LegacyPolicyMapping(
                country_id="uk",
                legacy_policy_id=OTHER_DYNAMIC_POLICY,
                policy_id=policy_id,
                dynamic_id=add_dynamic(
                    session, uk_catalog, {INCOME_ELASTICITY: {FIRST_PERIOD: -0.07}}
                ),
                source_policy_hash=hash_object(policy_json),
            )
        )
        report_id = store_report_on(session, saved_reports.service.catalog, policy_id)
        return add_saved_report(session, report_id)


@pytest.fixture
def saved_on_a_copy_another_policy_replaces(
    policy_sessions: sessionmaker[OrmSession],
    v2_owner_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    stored_rows: StoredRows,
    saved_reports: SavedReportRows,
) -> UUID:
    """Store a saved report on an old copy that no API v1 policy names.

    Another API v1 policy sets the same value under the old path. Its own old
    copy names the parameter under both names, so it is another policy, and
    the run gives it a new copy with the saved report's old copy's values.
    Return the saved report's ID.
    """
    policy_json = {OLD_MAIN_RATE: {FIRST_PERIOD: 0.3}}
    with policy_sessions.begin() as session:
        add_v1_policy(session, ANOTHER_POLICY_WITH_ITS_VALUES, policy_json)
    with v2_owner_sessions.begin() as session:
        session.add(
            LegacyPolicyMapping(
                country_id="uk",
                legacy_policy_id=ANOTHER_POLICY_WITH_ITS_VALUES,
                policy_id=add_v2_policy(
                    session,
                    uk_catalog,
                    {
                        OLD_MAIN_RATE: {FIRST_PERIOD: 0.3},
                        MAIN_RATE: {FIRST_PERIOD: 0.3},
                    },
                ),
                source_policy_hash=hash_object(policy_json),
            )
        )
        report_id = store_report_on(
            session, saved_reports.service.catalog, stored_rows.unmapped_policy_id
        )
        return add_saved_report(session, report_id)


def _left(document: dict[str, Any]) -> dict[UUID, dict[str, Any]]:
    """Return the saved reports a run left, by ID."""
    return {
        UUID(row["id"]): row for row in document["user_report_associations"]["left"]
    }


def _moved(document: dict[str, Any]) -> dict[UUID, dict[str, Any]]:
    """Return the saved reports a run moved, or a dry run would, by ID."""
    return {
        UUID(row["id"]): row for row in document["user_report_associations"]["moved"]
    }


def test_a_saved_report_moves_to_an_earlier_versions_copy_after_a_py_upgrade(
    tmp_path: Path,
    v2_owner_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """A run on a later .py version moves what an earlier run couldn't.

    The earlier run made the new copy on its own catalog version. The
    simulation service reads a policy's values by their parameters' names, so
    that copy calculates on the later version what the old copy did.
    """
    saved_reports.service.unavailable = True
    exit_code, first = run_paths(
        "--apply", "--backup-file", str(tmp_path / "first.jsonl")
    )
    assert exit_code == 1, first
    saved_reports.service.unavailable = False
    with v2_owner_sessions.begin() as session:
        publish_next_catalog(session, uk_catalog)

    exit_code, second = run_paths(
        "--apply", "--backup-file", str(tmp_path / "second.jsonl"), version=NEXT_VERSION
    )

    assert exit_code == 0, second
    assert second["closing_check"]["passed"] is True
    assert second["api_v2_policies"]["new_copies"] == []
    moved = _moved(second)
    assert moved.keys() == set(saved_reports.without_runs)
    assert {row["new_copies"][0]["policy_id"] for row in moved.values()} == {
        str(new_copy_id(first, SAVED_AND_REPORTED))
    }


def test_a_saved_report_on_an_old_copy_that_nothing_replaced_passes_the_check(
    tmp_path: Path,
    v2_owner_sessions: sessionmaker[Session],
    stored_rows: StoredRows,
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """It is listed, as ``no_new_copy``, and the run succeeds.

    No API v1 policy names this old copy, so no run gives it a new copy, and
    no policy has its values under current names. Nothing the operator does
    would let the run move it.
    """
    with v2_owner_sessions.begin() as session:
        report_id = store_report_on(
            session, saved_reports.service.catalog, stored_rows.unmapped_policy_id
        )
        saved_id = add_saved_report(session, report_id)

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    check = document["closing_check"]
    assert check["passed"] is True
    assert check["saved_reports_without_runs_on_an_old_copy"] == {"no_new_copy": 1}
    assert _left(document)[saved_id]["reason"] == "no_new_copy"
    assert _left(document)[saved_id]["old_policy_ids"] == [
        str(stored_rows.unmapped_policy_id)
    ]
    assert _moved(document).keys() == set(saved_reports.without_runs)


def test_a_report_not_sent_again_on_an_old_copy_nothing_replaced_passes_the_check(
    tmp_path: Path,
    v2_owner_sessions: sessionmaker[Session],
    stored_rows: StoredRows,
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """It is ``no_new_copy`` too, though its definition can't be sent again.

    No run could move it either way, whatever the order of the plan's checks.
    """
    with v2_owner_sessions.begin() as session:
        report_id = store_report_on(
            session, saved_reports.service.catalog, stored_rows.unmapped_policy_id
        )
        session.get_one(Report, report_id).inputs = {"spm": {"include_childcare": True}}
        saved_id = add_saved_report(session, report_id)

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    assert _left(document)[saved_id]["reason"] == "no_new_copy"
    assert document["closing_check"]["passed"] is True


def test_a_dry_run_lists_a_move_whose_old_copys_dynamic_has_other_values(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    saved_on_a_copy_with_another_dynamic: UUID,
    run_paths: Callable[..., CommandRun],
) -> None:
    """The run moves it, so the dry run lists it as a move.

    The new copy's policy has the old copy's policy values under current
    names. A moved report's sides keep their dynamics, so the copy's dynamic
    doesn't count.
    """
    monkeypatch.chdir(tmp_path)

    exit_code, planned = run_paths("--dry-run")

    assert exit_code == 0, planned
    assert saved_on_a_copy_with_another_dynamic in _moved(planned)
    exit_code, applied = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )
    assert saved_on_a_copy_with_another_dynamic in _moved(applied)
    assert _moved(planned).keys() == _moved(applied).keys()


def test_a_dry_run_lists_a_move_to_the_new_copy_of_another_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    saved_on_a_copy_another_policy_replaces: UUID,
    run_paths: Callable[..., CommandRun],
) -> None:
    """The run moves it to any new copy with its old copy's values.

    So a dry run counts the new copy of every API v1 policy that a run copies,
    not only those of the old copy's own API v1 policies.
    """
    monkeypatch.chdir(tmp_path)

    exit_code, planned = run_paths("--dry-run")

    assert exit_code == 0, planned
    assert _moved(planned)[saved_on_a_copy_another_policy_replaces]["new_copies"][0][
        "new_copy_of_api_v1_policy_ids"
    ] == [ANOTHER_POLICY_WITH_ITS_VALUES]
    exit_code, applied = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )
    assert saved_on_a_copy_another_policy_replaces in _moved(applied)
    assert _moved(planned).keys() == _moved(applied).keys()


def test_a_dry_run_leaves_a_report_whose_sides_use_no_old_copy_as_a_run_does(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    v2_owner_sessions: sessionmaker[Session],
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """The report's own policy is the old copy, but neither simulation uses it.

    The definition with the old copy replaced is the report's own, so neither
    the dry run nor the run moves its saved reports.
    """
    monkeypatch.chdir(tmp_path)
    with v2_owner_sessions.begin() as session:
        reform = session.get_one(Simulation, saved_reports.economy.reform_simulation_id)
        reform.policy_id = None

    exit_code, planned = run_paths("--dry-run")
    assert exit_code == 0, planned
    exit_code, applied = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 1, applied
    for document in (planned, applied):
        left = _left(document)
        for saved_id in (saved_reports.economy_saved, saved_reports.team_saved):
            assert (left[saved_id]["reason"], left[saved_id]["detail"]) == (
                "definition_not_rebuilt",
                "no_side_uses_the_old_copy",
            )
        assert _moved(document).keys() == {saved_reports.budget_window_saved}


def test_a_report_on_another_dataset_than_the_running_regions_own_is_left(
    tmp_path: Path,
    v2_owner_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """The new report would use the running catalog's dataset for its region.

    Here API v1 runs a later .py version, whose UK-wide region has a dataset of
    another name, so a moved report would calculate other values.
    """
    with v2_owner_sessions.begin() as session:
        publish_next_catalog(session, uk_catalog, dataset_name="enhanced_frs_2024_25")

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl"), version=NEXT_VERSION
    )

    assert exit_code == 1, document
    left = _left(document)
    for saved_id in saved_reports.without_runs:
        assert (left[saved_id]["reason"], left[saved_id]["detail"]) == (
            "definition_not_rebuilt",
            "dataset_not_the_regions_own",
        )
    assert _moved(document) == {}
    assert saved_reports.service.requests == []


def _links(v2_sessions: sessionmaker[Session]) -> list[tuple[UUID, UUID, UUID]]:
    """Return each household link's saved report, household report and run."""
    with v2_sessions() as session:
        return list(
            session.execute(
                select(
                    col(UserReportUserHousehold.user_report_id),
                    col(UserReportUserHousehold.report_id),
                    col(UserReportUserHousehold.current_report_run_id),
                ).order_by(col(UserReportUserHousehold.id))
            ).tuples()
        )


def test_a_moved_saved_reports_household_links_keep_their_household_reports(
    tmp_path: Path,
    v2_owner_sessions: sessionmaker[Session],
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """A link's household report has a run, so it keeps its policy.

    Moving it would mean a new household report, and calculating it.
    """
    with v2_owner_sessions.begin() as session:
        link_household(
            session, saved_reports.service.catalog, saved_reports.economy_saved
        )
    links_before = _links(v2_owner_sessions)

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    assert saved_reports.economy_saved in _moved(document)
    assert _links(v2_owner_sessions) == links_before


def test_a_saved_household_report_without_runs_moves_to_the_new_copy(
    tmp_path: Path,
    v2_owner_sessions: sessionmaker[Session],
    saved_reports: SavedReportRows,
    stored_content: Callable[[], StoredContent],
    run_paths: Callable[..., CommandRun],
) -> None:
    """It gets the household report of the same household on the new copy."""
    with v2_owner_sessions.begin() as session:
        household_report = store_household_report(
            session, saved_reports.service.catalog
        )
        saved_id = add_saved_report(session, household_report.report_id)
        household_id = session.get_one(Report, household_report.report_id).household_id

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    assert document["closing_check"]["passed"] is True
    copy_id = new_copy_id(document, SAVED_AND_REPORTED)
    assert _moved(document)[saved_id]["new_copies"] == [
        {
            "old_policy_id": str(saved_reports.service.catalog.policy_id),
            "policy_id": str(copy_id),
        }
    ]
    new_report_id = saved_report_columns(stored_content)[saved_id]["report_id"]
    with v2_owner_sessions() as session:
        report = session.get_one(Report, new_report_id)
        reform = session.get_one(Simulation, report.reform_simulation_id)
        assert (report.type, report.household_id) == ("household", household_id)
        assert reform.policy_id == copy_id


def test_a_saved_report_the_service_refuses_is_left_with_the_refusals_code(
    tmp_path: Path,
    stored_content: Callable[[], StoredContent],
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """It keeps its report and fails the check; the document names the code."""
    saved_reports.service.refusing = True
    before = saved_report_columns(stored_content)

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 1, document
    assert document["closing_check"]["saved_reports_without_runs_on_an_old_copy"] == {
        "failed": 3
    }
    left = _left(document)
    for saved_id in saved_reports.without_runs:
        assert left[saved_id]["reason"] == "failed"
        assert left[saved_id]["detail"]["error"] == "ReportSubmissionRefusedError"
        assert left[saved_id]["detail"]["code"] == "unknown_region"
    assert saved_report_columns(stored_content) == before


def test_a_database_error_moving_a_saved_report_names_only_its_class(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """A database error's text holds its statement and values: the document doesn't."""
    statement = "UPDATE user_report_associations SET report_id = %(report_id)s"
    cause = Exception("could not reach the database host")

    def refuse(*_args: object) -> bool:
        raise OperationalError(statement, {"report_id": "a value"}, cause)

    monkeypatch.setattr("scripts.saved_report_moves._move", refuse)

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 1, document
    left = _left(document)
    for saved_id in saved_reports.without_runs:
        assert left[saved_id]["reason"] == "failed"
        assert left[saved_id]["detail"] == {"error": "OperationalError"}
