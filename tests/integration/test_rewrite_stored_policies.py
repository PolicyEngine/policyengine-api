"""Stored policies name current parameter paths, in both APIs' databases.

New policies and dynamics are stored under current paths by every create
route. ``scripts/rewrite_stored_policies.py paths`` moves the ones stored
before. API v2's tables are read and written as API v1's runtime role, as in
staging and production.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlmodel import col

from policyengine_api.data.v1_models import Policy as V1Policy
from policyengine_api.data.v2.catalog.catalog_selection_validation import (
    MetadataCatalogNotPublishedError,
)
from policyengine_api.data.v2.models import (
    BudgetWindowRun,
    Dynamic,
    DynamicParameter,
    DynamicParameterValue,
    LegacyPolicyMapping,
    Parameter,
    ParameterValue,
    Policy,
    Report,
    ReportRun,
    Simulation,
    SimulationRun,
)
from policyengine_api.utils import hash_object
from scripts.migrate_saved_records_to_api_v2 import MissingSettingError
from scripts.stored_policy_paths import PolicyDatabases
from scripts.stored_row_rewrites import BackupFile, backed_up_transaction, restore
from tests.integration.saved_report_rows import (
    SavedReportRows,
    store_saved_reports,
)
from tests.integration.stored_old_path_rows import (
    BOTH_NAMES_DIFFERENT_VALUES,
    BOTH_NAMES_SEPARATE_PERIODS,
    CURRENT_ADDITIONAL_RATE,
    CURRENT_LABOUR_SUPPLY,
    NO_OLD_PATH,
    OLD_ADDITIONAL_RATE_POLICY,
    OLD_LABOUR_SUPPLY,
    REWRITTEN_IDS,
    SAME_CONTENT_OTHER_LABEL,
    SAVED_AND_REPORTED,
    UK_POLICY_JSON,
    US_PAYROLL_CAP,
    WITHOUT_A_COPY,
    StoredRows,
    add_v1_policy,
    add_v2_policy,
    every_row,
    store_policies_under_old_paths,
)
from tests.integration.stored_policy_rewrite_runs import (
    copies_mapped,
    paths_runner,
    refused_updates,
    saved_policy_ids,
    v1_policies,
)
from tests.integration.stored_policy_rewrite_support import (
    ADDITIONAL_RATE,
    FIRST_PERIOD,
    INCOME_ELASTICITY,
    MAIN_RATE,
    OLD_INCOME_ELASTICITY,
    OLD_MAIN_RATE,
    PERSONAL_ALLOWANCE,
    RUNNING_VERSION,
    SECOND_PERIOD,
    StoredCatalog,
    emptied_v1_sessions,
    uk_catalog_in,
    v1_policy_client,
    v2_client,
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


@pytest.fixture
def uk_catalog(v2_owner_sessions: sessionmaker[Session]) -> Iterator[StoredCatalog]:
    yield from uk_catalog_in(v2_owner_sessions)


@pytest.fixture
def policy_sessions(
    v1_sessions: sessionmaker[OrmSession],
) -> Iterator[sessionmaker[OrmSession]]:
    yield from emptied_v1_sessions(v1_sessions)


@pytest.fixture
def runtime_sessions(
    managed_v2_roles: ManagedV2Roles,
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
) -> sessionmaker[Session]:
    """Open API v2 sessions as API v1's runtime role."""
    return v2_sessions_as_role(managed_v2_roles.runtime)


def _v2_content(
    catalog: StoredCatalog, values_by_name: dict[str, float]
) -> dict[str, object]:
    return {
        "country_id": "uk",
        "tax_benefit_model_id": str(catalog.model_id),
        "parameter_values": [
            {
                "parameter_id": str(catalog.parameter_ids[name]),
                "value": value,
                "start_date": "2026-01-01T00:00:00Z",
                "end_date": "2026-12-31T00:00:00Z",
            }
            for name, value in values_by_name.items()
        ],
    }


def _stored_by_v1(
    monkeypatch: pytest.MonkeyPatch,
    v1_sessions: sessionmaker[OrmSession],
    values_by_name: dict[str, float],
) -> dict[str, float]:
    """Create a policy with ``POST /uk/policy``, and return the stored row's values."""
    response = v1_policy_client(monkeypatch, v1_sessions).post(
        "/uk/policy",
        json={
            "data": {
                name: {FIRST_PERIOD: value} for name, value in values_by_name.items()
            }
        },
    )
    assert response.status_code == 201, response.text
    with v1_sessions() as session:
        policy = session.scalars(select(V1Policy)).one()
    assert policy.policy_hash == hash_object(policy.policy_json)
    return {name: periods[FIRST_PERIOD] for name, periods in policy.policy_json.items()}


def _stored_by_v2(
    v2_sessions: sessionmaker[Session],
    catalog: StoredCatalog,
    route: str,
    values_by_name: dict[str, float],
) -> dict[str, float]:
    """Create a policy or dynamic on API v2, and return the stored rows' values."""
    response = v2_client(v2_sessions).post(
        f"{route}?country_id=uk", json=_v2_content(catalog, values_by_name)
    )
    assert response.status_code == 201, response.text
    item = response.json()["result"]["item"]
    statement = (
        select(col(DynamicParameter.name), col(DynamicParameterValue.value_json))
        .join(
            DynamicParameterValue,
            col(DynamicParameterValue.dynamic_parameter_id) == col(DynamicParameter.id),
        )
        .where(col(DynamicParameterValue.dynamic_id) == UUID(item["id"]))
        if route == "/v2/dynamics"
        else select(col(Parameter.name), col(ParameterValue.value_json))
        .join(ParameterValue, col(ParameterValue.parameter_id) == col(Parameter.id))
        .where(col(ParameterValue.policy_id) == UUID(item["id"]))
    )
    with v2_sessions() as session:
        stored = dict(session.execute(statement).tuples().all())
    assert stored == {
        value["parameter_name"]: value["value"] for value in item["parameter_values"]
    }
    return stored


@pytest.mark.parametrize(
    ("route", "sent_values", "stored_values"),
    [
        (
            "/uk/policy",
            {OLD_MAIN_RATE: 0.1, ADDITIONAL_RATE: 0.03},
            {MAIN_RATE: 0.1, ADDITIONAL_RATE: 0.03},
        ),
        (
            "/v2/policies",
            {OLD_MAIN_RATE: 0.1, ADDITIONAL_RATE: 0.03},
            {MAIN_RATE: 0.1, ADDITIONAL_RATE: 0.03},
        ),
        (
            "/v2/dynamics",
            {OLD_INCOME_ELASTICITY: -0.05},
            {INCOME_ELASTICITY: -0.05},
        ),
    ],
    ids=["v1-policy", "v2-policy", "v2-dynamic"],
)
def test_created_policy_stores_current_paths(  # noqa: PLR0913  # both databases' fixtures, then the case
    monkeypatch: pytest.MonkeyPatch,
    policy_sessions: sessionmaker[OrmSession],
    runtime_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    route: str,
    sent_values: dict[str, float],
    stored_values: dict[str, float],
) -> None:
    """A policy or dynamic sent under an old path is stored under the current one."""
    stored = (
        _stored_by_v1(monkeypatch, policy_sessions, sent_values)
        if route == "/uk/policy"
        else _stored_by_v2(runtime_sessions, uk_catalog, route, sent_values)
    )

    assert stored == stored_values


@pytest.mark.parametrize(
    ("route", "old_name", "current_name"),
    [
        ("/uk/policy", OLD_MAIN_RATE, MAIN_RATE),
        ("/v2/policies", OLD_MAIN_RATE, MAIN_RATE),
        ("/v2/dynamics", OLD_INCOME_ELASTICITY, INCOME_ELASTICITY),
    ],
    ids=["v1-policy", "v2-policy", "v2-dynamic"],
)
def test_two_names_of_one_parameter_with_different_values_answer_400(  # noqa: PLR0913  # both databases' fixtures, then the case
    monkeypatch: pytest.MonkeyPatch,
    policy_sessions: sessionmaker[OrmSession],
    runtime_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    route: str,
    old_name: str,
    current_name: str,
) -> None:
    """The refusal names both paths, and nothing is stored."""
    values = {old_name: 0.1, current_name: 0.2}
    if route == "/uk/policy":
        response = v1_policy_client(monkeypatch, policy_sessions).post(
            route,
            json={"data": {name: {FIRST_PERIOD: values[name]} for name in values}},
        )
        assert [error["name"] for error in response.get_json()["errors"]] == [
            old_name,
            current_name,
        ]
    else:
        response = v2_client(runtime_sessions).post(
            f"{route}?country_id=uk", json=_v2_content(uk_catalog, values)
        )

    assert response.status_code == 400, response.text
    assert old_name in response.text
    assert current_name in response.text
    with policy_sessions() as v1_session, runtime_sessions() as v2_session:
        assert v1_session.scalars(select(V1Policy)).all() == []
        for model in (Policy, Dynamic):
            stored_on_catalog = select(col(model.id)).where(
                col(model.tax_benefit_model_id) == uk_catalog.model_id
            )
            assert v2_session.scalars(stored_on_catalog).all() == []


@pytest.mark.parametrize(
    ("route", "old_name", "current_name"),
    [
        ("/v2/policies", OLD_MAIN_RATE, MAIN_RATE),
        ("/v2/dynamics", OLD_INCOME_ELASTICITY, INCOME_ELASTICITY),
    ],
    ids=["v2-policy", "v2-dynamic"],
)
def test_two_ids_of_one_parameter_with_equal_values_are_stored_once(
    runtime_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    route: str,
    old_name: str,
    current_name: str,
) -> None:
    stored = _stored_by_v2(
        runtime_sessions, uk_catalog, route, {old_name: 0.1, current_name: 0.1}
    )

    assert stored == {current_name: 0.1}


def test_a_policy_sent_again_is_the_stored_one_with_the_lowest_id(
    monkeypatch: pytest.MonkeyPatch, policy_sessions: sessionmaker[OrmSession]
) -> None:
    """Rewriting can leave two policies with one content; API v1 returns the first."""
    policy_json = {MAIN_RATE: {FIRST_PERIOD: 0.1}}
    with policy_sessions.begin() as session:
        for policy_id in (12, 11):
            session.add(
                V1Policy(
                    id=policy_id,
                    country_id="uk",
                    label=None,
                    api_version="1.0.0",
                    policy_json=policy_json,
                    policy_hash=hash_object(policy_json),
                )
            )
    client = v1_policy_client(monkeypatch, policy_sessions)

    for sent_name in (MAIN_RATE, OLD_MAIN_RATE):
        response = client.post(
            "/uk/policy", json={"data": {sent_name: {FIRST_PERIOD: 0.1}}}
        )
        assert response.status_code == 200, response.text
        assert response.get_json()["result"] == {"policy_id": 11}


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
    policy_sessions: sessionmaker[OrmSession], runtime_sessions: sessionmaker[Session]
) -> Callable[[], StoredContent]:
    """Return a function that reads every row of the tables policies touch."""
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


def _saved_reports(
    stored_content: Callable[[], StoredContent],
) -> dict[UUID, dict[str, Any]]:
    """Return every saved report's columns, by its ID."""
    return {row["id"]: row for row in stored_content()["v2.user_report_associations"]}


def _new_copy_id(document: dict[str, Any], api_v1_policy_id: int) -> UUID:
    return next(
        UUID(copy["policy_id"])
        for copy in document["api_v2_policies"]["new_copies"]
        if copy["api_v1_policy_id"] == api_v1_policy_id
    )


def _policy_values(
    v2_sessions: sessionmaker[Session], policy_id: UUID
) -> dict[str, list[float]]:
    """Return an API v2 policy's values by parameter name, in date order."""
    statement = (
        select(col(Parameter.name), col(ParameterValue.value_json))
        .join(ParameterValue, col(ParameterValue.parameter_id) == col(Parameter.id))
        .where(col(ParameterValue.policy_id) == policy_id)
        .order_by(col(Parameter.name), col(ParameterValue.start_date))
    )
    values: dict[str, list[float]] = {}
    with v2_sessions() as session:
        for name, value in session.execute(statement).tuples():
            values.setdefault(name, []).append(value)
    return values


@pytest.mark.usefixtures("stored_rows")
def test_path_rewrite_is_repeatable(
    tmp_path: Path,
    policy_sessions: sessionmaker[OrmSession],
    runtime_sessions: sessionmaker[Session],
    stored_content: Callable[[], StoredContent],
    run_paths: Callable[..., CommandRun],
) -> None:
    """One run moves every policy it can, and a second one changes nothing."""
    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "first.jsonl")
    )

    assert exit_code == 0, document
    assert document["closing_check"]["passed"] is True
    assert document["api_v1_policies"]["rewritten"] == {
        "count": len(REWRITTEN_IDS),
        "ids": REWRITTEN_IDS,
    }
    policies = v1_policies(policy_sessions)
    for policy_id in REWRITTEN_IDS:
        policy_json, policy_hash = policies[policy_id]
        assert not {OLD_MAIN_RATE, OLD_INCOME_ELASTICITY} & policy_json.keys()
        assert policy_hash == hash_object(policy_json)
        if policy_id != WITHOUT_A_COPY:
            assert copies_mapped(runtime_sessions)[policy_id][2] == policy_hash
    assert policies[BOTH_NAMES_SEPARATE_PERIODS][0] == {
        MAIN_RATE: {FIRST_PERIOD: 0.1, SECOND_PERIOD: 0.2}
    }
    after_first_run = stored_content()

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "second.jsonl")
    )

    assert exit_code == 0, document
    assert document["api_v1_policies"]["rewritten"] == {"count": 0, "ids": []}
    assert document["legacy_policy_mappings"]["new_hash"] == {"count": 0, "ids": []}
    assert document["api_v2_policies"]["new_copies"] == []
    assert document["user_policies"]["moved"] == {"count": 0, "ids": []}
    assert stored_content() == after_first_run


def test_path_rewrite_and_restore_give_the_same_rows(
    tmp_path: Path,
    stored_content: Callable[[], StoredContent],
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """The undo puts every changed row back, and only the new copies stay.

    API v1's runtime role can't delete from ``policies``, so the undo lists
    them. The reports that moved saved reports got stay too: the simulation
    service stored them. Undoing again changes nothing.
    """
    before = stored_content()
    backup_file = tmp_path / "backup.jsonl"
    exit_code, applied = run_paths("--apply", "--backup-file", str(backup_file))
    assert exit_code == 0, applied
    assert stored_content() != before
    assert {
        UUID(saved["id"]) for saved in applied["user_report_associations"]["moved"]
    } == set(saved_reports.without_runs)

    exit_code, restored = run_paths("--restore", str(backup_file))

    assert exit_code == 0, restored
    after = stored_content()
    new_policy_ids = {
        copy["policy_id"]
        for copy in applied["api_v2_policies"]["new_copies"]
        if copy["policy_created"]
    }
    assert new_policy_ids
    assert {
        (row["table"], row["key"]["id"], row["reason"]) for row in restored["left"]
    } == {
        ("policies", policy_id, "role_may_not_delete") for policy_id in new_policy_ids
    }
    for table, policy_column in (
        ("v2.policies", "id"),
        ("v2.parameter_values", "policy_id"),
    ):
        after[table] = [
            row for row in after[table] if str(row[policy_column]) not in new_policy_ids
        ]
    service = saved_reports.service
    after["v2.reports"] = [
        row for row in after["v2.reports"] if row["id"] not in service.stored_report_ids
    ]
    after["v2.simulations"] = [
        row
        for row in after["v2.simulations"]
        if row["id"] not in service.simulation_ids
    ]
    assert after == before

    exit_code, again = run_paths("--restore", str(backup_file))
    assert exit_code == 0, again
    assert again["put_back"] == 0
    assert again["already_put_back"] == restored["put_back"]


def test_a_dry_run_lists_what_a_run_changes_and_writes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stored_rows: StoredRows,
    stored_content: Callable[[], StoredContent],
    run_paths: Callable[..., CommandRun],
) -> None:
    monkeypatch.chdir(tmp_path)
    before = stored_content()

    exit_code, planned = run_paths("--dry-run")

    assert exit_code == 0, planned
    assert stored_content() == before
    assert list(tmp_path.iterdir()) == []
    old_copy_id = str(stored_rows.copies[SAVED_AND_REPORTED].policy_id)
    assert planned["named_by"] == {
        "reports": [
            {
                "id": str(stored_rows.report_id),
                "policy_ids": [old_copy_id],
                "report_runs": 0,
                "budget_window_runs": 0,
                "failed_runs": 0,
                "user_report_ids": [],
            }
        ],
        "simulations": [
            {"id": str(stored_rows.simulation_id), "policy_ids": [old_copy_id]}
        ],
        "household_jobs": [
            {"id": str(stored_rows.household_job_id), "policy_ids": [old_copy_id]}
        ],
    }
    assert planned["user_report_associations"] == {"moved": [], "left": []}
    assert planned["dynamics_naming_an_old_path"] == {"count": 0, "ids": []}
    assert planned["naming_a_payroll_cap"] == {
        "api_v1_policies": {"count": 1, "ids": [US_PAYROLL_CAP]},
        "api_v2_policies": {"count": 0, "ids": []},
        "api_v2_dynamics": {"count": 0, "ids": []},
    }

    exit_code, applied = run_paths("--apply")

    assert exit_code == 0, applied
    assert [path.name for path in tmp_path.iterdir()] == [applied["backup_file"]]
    assert planned["api_v1_policies"] == applied["api_v1_policies"]
    assert planned["legacy_policy_mappings"] == applied["legacy_policy_mappings"]
    assert planned["user_policies"] == applied["user_policies"]
    assert planned["api_v2_policies"]["left"] == applied["api_v2_policies"]["left"]
    assert [
        (copy["api_v1_policy_id"], copy["old_policy_id"], copy["user_policy_ids"])
        for copy in planned["api_v2_policies"]["new_copies"]
    ] == [
        (copy["api_v1_policy_id"], copy["old_policy_id"], copy["user_policy_ids"])
        for copy in applied["api_v2_policies"]["new_copies"]
    ]


def test_a_new_copy_takes_only_its_own_policys_saved_policies(
    tmp_path: Path,
    runtime_sessions: sessionmaker[Session],
    stored_rows: StoredRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """Two API v1 policies share one copy, and so does a saved policy of neither."""
    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    old_copy_id = stored_rows.copies[SAVED_AND_REPORTED].policy_id
    mappings = copies_mapped(runtime_sessions)
    new_copy_id = mappings[SAVED_AND_REPORTED][0]
    assert new_copy_id != old_copy_id
    assert mappings[SAME_CONTENT_OTHER_LABEL][0] == new_copy_id
    assert _policy_values(runtime_sessions, new_copy_id) == {
        MAIN_RATE: [0.1, 0.11],
        PERSONAL_ALLOWANCE: [15000],
    }
    assert _policy_values(runtime_sessions, old_copy_id) == {
        OLD_MAIN_RATE: [0.1, 0.11],
        PERSONAL_ALLOWANCE: [15000],
    }
    # The policy that already has the content is the new copy.
    assert (
        mappings[OLD_ADDITIONAL_RATE_POLICY][0] == mappings[CURRENT_ADDITIONAL_RATE][0]
    )
    assert saved_policy_ids(runtime_sessions) == {
        stored_rows.saved_by_legacy_id: new_copy_id,
        stored_rows.saved_by_mirror: new_copy_id,
        stored_rows.saved_without_v1: old_copy_id,
        stored_rows.saved_of_left_policy: stored_rows.copies[
            BOTH_NAMES_DIFFERENT_VALUES
        ].policy_id,
        stored_rows.saved_of_unmapped_policy: stored_rows.unmapped_policy_id,
    }
    left = {row["id"]: row for row in document["user_policies"]["left"]}
    assert left[str(stored_rows.saved_without_v1)] == {
        "id": str(stored_rows.saved_without_v1),
        "policy_id": str(old_copy_id),
        "reason": "not_of_the_copys_api_v1_policy",
        "api_v1_policy_ids": [SAVED_AND_REPORTED, SAME_CONTENT_OTHER_LABEL],
        "own_api_v1_policy_ids": [],
    }


def test_one_of_two_policies_that_share_a_copy_is_rewritten(
    tmp_path: Path,
    policy_sessions: sessionmaker[OrmSession],
    runtime_sessions: sessionmaker[Session],
    stored_rows: StoredRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """Only the policy with the old name changes, and both keep the shared copy.

    The copy already had the current labour-supply name, so no new one is made.
    """
    before = copies_mapped(runtime_sessions)

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    shared = stored_rows.copies[OLD_LABOUR_SUPPLY]
    assert shared == stored_rows.copies[CURRENT_LABOUR_SUPPLY]
    mappings = copies_mapped(runtime_sessions)
    assert mappings[CURRENT_LABOUR_SUPPLY] == before[CURRENT_LABOUR_SUPPLY]
    policy_json, policy_hash = v1_policies(policy_sessions)[OLD_LABOUR_SUPPLY]
    assert policy_json == UK_POLICY_JSON[CURRENT_LABOUR_SUPPLY]
    assert mappings[OLD_LABOUR_SUPPLY] == (
        shared.policy_id,
        shared.dynamic_id,
        policy_hash,
    )


def test_reports_keep_their_policy(
    tmp_path: Path,
    stored_rows: StoredRows,
    stored_content: Callable[[], StoredContent],
    run_paths: Callable[..., CommandRun],
) -> None:
    """A run changes no report, simulation or household job, in either API."""
    before = stored_content()

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    after = stored_content()
    for table in (
        "v1.simulations",
        "v1.report_outputs",
        "v2.reports",
        "v2.simulations",
        "v2.household_jobs",
    ):
        assert after[table] == before[table]
    (report,) = after["v2.reports"]
    assert report["policy_id"] == stored_rows.copies[SAVED_AND_REPORTED].policy_id
    records = document["closing_check"]["records_by_policy"]
    assert {
        name: (counts["before"], counts["after"]) for name, counts in records.items()
    } == {
        "reports": (1, 1),
        "simulations": (1, 1),
        "household_jobs": (1, 1),
        "api_v1_reports": (1, 1),
    }


def test_policies_that_cannot_be_rewritten_are_left_and_listed(
    tmp_path: Path,
    policy_sessions: sessionmaker[OrmSession],
    runtime_sessions: sessionmaker[Session],
    stored_rows: StoredRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """One sets both names differently, and one has no API v1 policy behind it."""
    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    policy_json = UK_POLICY_JSON[BOTH_NAMES_DIFFERENT_VALUES]
    assert v1_policies(policy_sessions)[BOTH_NAMES_DIFFERENT_VALUES] == (
        policy_json,
        hash_object(policy_json),
    )
    assert document["api_v1_policies"]["left"] == [
        {
            "id": BOTH_NAMES_DIFFERENT_VALUES,
            "reason": "conflicting_values",
            "parameter_names": [OLD_MAIN_RATE, MAIN_RATE],
        }
    ]
    left = {row["id"]: row for row in document["api_v2_policies"]["left"]}
    left_copy_id = stored_rows.copies[BOTH_NAMES_DIFFERENT_VALUES].policy_id
    assert left[str(left_copy_id)] == {
        "id": str(left_copy_id),
        "reason": "api_v1_policy_left",
        "api_v1_policy_ids": [BOTH_NAMES_DIFFERENT_VALUES],
        "user_policy_ids": [str(stored_rows.saved_of_left_policy)],
    }
    assert left[str(stored_rows.unmapped_policy_id)] == {
        "id": str(stored_rows.unmapped_policy_id),
        "reason": "no_api_v1_policy",
        "api_v1_policy_ids": [],
        "user_policy_ids": [str(stored_rows.saved_of_unmapped_policy)],
    }
    assert _policy_values(runtime_sessions, stored_rows.unmapped_policy_id) == {
        OLD_MAIN_RATE: [0.3]
    }
    assert document["closing_check"]["still_naming_an_old_path"] == {
        "api_v1_policies": {"conflicting_values": 1},
        "api_v2_policies": {
            "api_v1_policy_left": 1,
            "no_api_v1_policy": 1,
            "replaced_by_a_new_copy": 3,
        },
        "user_policies": {
            "api_v1_policy_left": 1,
            "no_api_v1_policy": 1,
            "not_of_the_copys_api_v1_policy": 1,
        },
    }


@pytest.mark.usefixtures("stored_rows")
def test_a_row_that_fails_leaves_the_others_rewritten(
    tmp_path: Path,
    policy_sessions: sessionmaker[OrmSession],
    stored_content: Callable[[], StoredContent],
    run_paths: Callable[..., CommandRun],
) -> None:
    """A failure after a batch's updates were sent undoes only the failing row's.

    The run reports it and exits 1. The undo then gives the rows from before.
    """
    before = stored_content()

    backup_file = tmp_path / "backup.jsonl"
    with refused_updates(
        V1Policy, lambda policy: policy.id == SAME_CONTENT_OTHER_LABEL
    ):
        exit_code, document = run_paths("--apply", "--backup-file", str(backup_file))

    assert exit_code == 1
    assert document["closing_check"]["passed"] is False
    assert document["api_v1_policies"]["rewritten"]["ids"] == [
        policy_id
        for policy_id in REWRITTEN_IDS
        if policy_id != SAME_CONTENT_OTHER_LABEL
    ]
    assert {
        "id": SAME_CONTENT_OTHER_LABEL,
        "reason": "failed",
        "error": "OperationalError",
    } in document["api_v1_policies"]["left"]
    policy_json = UK_POLICY_JSON[SAME_CONTENT_OTHER_LABEL]
    assert v1_policies(policy_sessions)[SAME_CONTENT_OTHER_LABEL] == (
        policy_json,
        hash_object(policy_json),
    )

    # A later run rewrites the policy that failed, and both can be undone.
    second_backup_file = tmp_path / "second.jsonl"
    exit_code, document = run_paths("--apply", "--backup-file", str(second_backup_file))
    assert exit_code == 0, document
    assert document["api_v1_policies"]["rewritten"]["ids"] == [SAME_CONTENT_OTHER_LABEL]
    for file in (second_backup_file, backup_file):
        exit_code, document = run_paths("--restore", str(file))
        assert exit_code == 0, document
    after = stored_content()
    for table in ("v1.policy", "v2.legacy_policy_mappings", "v2.user_policies"):
        assert after[table] == before[table]


@pytest.mark.usefixtures("stored_rows")
def test_a_run_finishes_one_that_stopped_between_the_databases(
    tmp_path: Path,
    policy_sessions: sessionmaker[OrmSession],
    runtime_sessions: sessionmaker[Session],
    run_paths: Callable[..., CommandRun],
) -> None:
    """API v1's rows were written and API v2's mappings weren't."""
    old_policies = v1_policies(policy_sessions)
    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "first.jsonl")
    )
    assert exit_code == 0, document
    finished = copies_mapped(runtime_sessions)
    with runtime_sessions.begin() as session:
        for mapping in session.scalars(
            select(LegacyPolicyMapping).where(
                col(LegacyPolicyMapping.legacy_policy_id).in_(REWRITTEN_IDS)
            )
        ):
            mapping.source_policy_hash = old_policies[mapping.legacy_policy_id][1]

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "second.jsonl")
    )

    assert exit_code == 0, document
    assert document["legacy_policy_mappings"]["new_hash"]["ids"] == [
        policy_id for policy_id in REWRITTEN_IDS if policy_id != WITHOUT_A_COPY
    ]
    assert copies_mapped(runtime_sessions) == finished


@pytest.mark.usefixtures("stored_rows")
def test_a_copy_that_cannot_be_made_is_listed_and_fails_the_check(
    tmp_path: Path,
    policy_sessions: sessionmaker[OrmSession],
    v2_owner_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    run_paths: Callable[..., CommandRun],
) -> None:
    """The running catalog lacks one of the policy's parameters."""
    policy_id = 20
    policy_json = {
        OLD_MAIN_RATE: {FIRST_PERIOD: 0.4},
        "gov.removed": {FIRST_PERIOD: 1},
    }
    with policy_sessions.begin() as session:
        add_v1_policy(session, policy_id, policy_json)
    with v2_owner_sessions.begin() as session:
        copy_id = add_v2_policy(
            session, uk_catalog, {OLD_MAIN_RATE: {FIRST_PERIOD: 0.4}}
        )
        session.add(
            LegacyPolicyMapping(
                country_id="uk",
                legacy_policy_id=policy_id,
                policy_id=copy_id,
                source_policy_hash=hash_object(policy_json),
            )
        )
    expected = {
        "id": str(copy_id),
        "reason": "copy_failed",
        "api_v1_policy_ids": [policy_id],
        "user_policy_ids": [],
        "errors": {str(policy_id): "missing_parameters"},
    }

    exit_code, planned = run_paths("--dry-run")
    assert exit_code == 0, planned
    assert expected in planned["api_v2_policies"]["left"]

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )
    assert exit_code == 1
    assert expected in document["api_v2_policies"]["left"]
    assert document["closing_check"]["mappings"]["wrong"] == [
        {"api_v1_policy_id": policy_id, "problem": "values"}
    ]


def _set_source_hash(
    v2_sessions: sessionmaker[Session], policy_id: int, source_policy_hash: str
) -> None:
    with v2_sessions.begin() as session:
        session.scalars(
            select(LegacyPolicyMapping).where(
                col(LegacyPolicyMapping.legacy_policy_id) == policy_id
            )
        ).one().source_policy_hash = source_policy_hash


@pytest.mark.usefixtures("stored_rows")
def test_a_mapping_left_with_its_old_hash_fails_the_check(
    tmp_path: Path,
    policy_sessions: sessionmaker[OrmSession],
    runtime_sessions: sessionmaker[Session],
    run_paths: Callable[..., CommandRun],
) -> None:
    """An earlier run stopped before writing it, and this one can't write it."""
    old_hash = v1_policies(policy_sessions)[OLD_LABOUR_SUPPLY][1]
    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "first.jsonl")
    )
    assert exit_code == 0, document
    _set_source_hash(runtime_sessions, OLD_LABOUR_SUPPLY, old_hash)

    with refused_updates(LegacyPolicyMapping):
        exit_code, document = run_paths(
            "--apply", "--backup-file", str(tmp_path / "second.jsonl")
        )

    assert exit_code == 1
    assert document["legacy_policy_mappings"]["new_hash"] == {"count": 0, "ids": []}
    assert document["legacy_policy_mappings"]["failed"] == [
        {"api_v1_policy_id": OLD_LABOUR_SUPPLY, "error": "OperationalError"}
    ]
    assert document["closing_check"]["passed"] is False
    assert document["closing_check"]["mappings"]["wrong"] == [
        {"api_v1_policy_id": OLD_LABOUR_SUPPLY, "problem": "hash"}
    ]


@pytest.mark.usefixtures("stored_rows")
def test_one_run_corrects_a_mapping_that_had_another_hash(
    tmp_path: Path,
    policy_sessions: sessionmaker[OrmSession],
    runtime_sessions: sessionmaker[Session],
    run_paths: Callable[..., CommandRun],
) -> None:
    """Its copy has the policy's values, so only the hash was wrong."""
    _set_source_hash(runtime_sessions, OLD_LABOUR_SUPPLY, "another hash")
    _, planned = run_paths("--dry-run")
    assert OLD_LABOUR_SUPPLY in planned["legacy_policy_mappings"]["new_hash"]["ids"]

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    assert document["legacy_policy_mappings"] == planned["legacy_policy_mappings"]
    new_hash = v1_policies(policy_sessions)[OLD_LABOUR_SUPPLY][1]
    assert copies_mapped(runtime_sessions)[OLD_LABOUR_SUPPLY][2] == new_hash


@pytest.mark.usefixtures("stored_rows")
def test_a_failed_policy_without_a_copy_fails_the_check(
    tmp_path: Path, run_paths: Callable[..., CommandRun]
) -> None:
    """No other condition of the check notices it."""
    with refused_updates(V1Policy, lambda policy: policy.id == WITHOUT_A_COPY):
        exit_code, document = run_paths(
            "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
        )

    assert exit_code == 1
    assert document["closing_check"]["passed"] is False
    assert document["closing_check"]["mappings"]["wrong"] == []


@pytest.mark.usefixtures("stored_rows")
def test_a_run_without_a_published_catalog_changes_nothing(
    tmp_path: Path,
    stored_content: Callable[[], StoredContent],
    run_paths: Callable[..., CommandRun],
) -> None:
    before = stored_content()

    with pytest.raises(MetadataCatalogNotPublishedError):
        run_paths(
            "--apply",
            "--backup-file",
            str(tmp_path / "backup.jsonl"),
            version="0.0.0",
        )

    assert stored_content() == before


@pytest.mark.usefixtures("stored_rows")
def test_the_undo_knows_a_number_that_mysql_wrote_in_another_form(
    tmp_path: Path, policy_sessions: sessionmaker[OrmSession]
) -> None:
    """MySQL's JSON has no integer this large, and stores it as a float."""
    databases = PolicyDatabases(
        v1_sessions=policy_sessions,
        v2_sessions=policy_sessions,
        running_policyengine_version=RUNNING_VERSION,
        environment="test",
        api_v1_instance="test instance",
    )
    database = databases.v1
    before = v1_policies(policy_sessions)
    backup_path = tmp_path / "backup.jsonl"
    with (
        BackupFile(backup_path, command="test", environment=databases.names) as backup,
        backed_up_transaction(database, backup) as changes,
    ):
        policy = changes.session.scalars(
            select(V1Policy).where(V1Policy.id == NO_OLD_PATH)
        ).one()
        changes.change(policy, policy_json={PERSONAL_ALLOWANCE: {FIRST_PERIOD: 10**20}})

    restored = restore(
        backup_path, [database], command="test", environment=databases.names
    )

    assert restored.put_back == 1
    assert v1_policies(policy_sessions) == before


def _definition(v2_sessions: sessionmaker[Session], report_id: UUID) -> dict[str, Any]:
    """Return what a report calculates: its kind, place, year and two sides."""
    with v2_sessions() as session:
        report = session.get_one(Report, report_id)
        baseline = session.get_one(Simulation, report.baseline_simulation_id)
        reform = session.get_one(Simulation, report.reform_simulation_id)
        return {
            "type": report.type,
            "year": report.year,
            "region_id": report.region_id,
            "dataset_id": report.dataset_id,
            "budget_window_size": report.budget_window_size,
            "baseline": (baseline.policy_id, baseline.dynamic_id),
            "reform": (reform.policy_id, reform.dynamic_id),
        }


def test_a_saved_report_without_runs_moves_to_the_new_copy(
    tmp_path: Path,
    runtime_sessions: sessionmaker[Session],
    stored_content: Callable[[], StoredContent],
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """Each moves to the report with the new copy in place of the old one.

    The economy report's two saved reports, a user's and a team's, move to
    one new report, and the budget window's to another.
    """
    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    assert document["closing_check"]["passed"] is True
    assert document["closing_check"]["saved_reports_without_runs_on_an_old_copy"] == {}
    new_copy_id = _new_copy_id(document, SAVED_AND_REPORTED)
    saved = _saved_reports(stored_content)
    economy_id = saved[saved_reports.economy_saved]["report_id"]
    window_id = saved[saved_reports.budget_window_saved]["report_id"]
    assert saved[saved_reports.team_saved]["report_id"] == economy_id
    assert {economy_id, window_id} == saved_reports.service.stored_report_ids
    for old_report, new_report_id in (
        (saved_reports.economy, economy_id),
        (saved_reports.budget_window, window_id),
    ):
        old_definition = _definition(runtime_sessions, old_report.report_id)
        assert old_definition["reform"] == (
            saved_reports.service.catalog.policy_id,
            None,
        )
        assert _definition(runtime_sessions, new_report_id) == old_definition | {
            "reform": (new_copy_id, None)
        }
    old_copy_id = str(saved_reports.service.catalog.policy_id)
    assert sorted(
        (row["id"], row["old_report_id"], row["report_id"], row["new_copies"])
        for row in document["user_report_associations"]["moved"]
    ) == sorted(
        (
            str(saved_id),
            str(old_report.report_id),
            str(new_report_id),
            [{"old_policy_id": old_copy_id, "policy_id": str(new_copy_id)}],
        )
        for saved_id, old_report, new_report_id in (
            (saved_reports.economy_saved, saved_reports.economy, economy_id),
            (saved_reports.team_saved, saved_reports.economy, economy_id),
            (saved_reports.budget_window_saved, saved_reports.budget_window, window_id),
        )
    )


def test_a_saved_report_with_a_run_keeps_its_report(
    tmp_path: Path,
    stored_content: Callable[[], StoredContent],
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """A report with a run keeps its saved reports, also when its runs all failed.

    The one whose runs all failed is listed.
    """
    before = _saved_reports(stored_content)

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    after = _saved_reports(stored_content)
    for saved_id in (saved_reports.calculated_saved, saved_reports.failed_saved):
        assert after[saved_id] == before[saved_id]
    assert after[saved_reports.calculated_saved]["current_report_run_id"] == (
        saved_reports.calculated_run_id
    )
    failed = saved_reports.failed_saved
    assert document["user_report_associations"]["left"] == [
        {
            "id": str(failed),
            "old_report_id": str(saved_reports.failed.report_id),
            "user_id": str(before[failed]["user_id"]),
            "old_policy_ids": [str(saved_reports.service.catalog.policy_id)],
            "reason": "every_run_failed",
        }
    ]


def test_a_moved_saved_report_keeps_its_id_and_settings(
    tmp_path: Path,
    stored_content: Callable[[], StoredContent],
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """Only its report changes: its name, settings, owner and times stay."""
    before = _saved_reports(stored_content)
    assert before[saved_reports.economy_saved]["provisions"]

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    after = _saved_reports(stored_content)
    assert after.keys() == before.keys()
    for saved_id in saved_reports.without_runs:
        assert after[saved_id]["report_id"] != before[saved_id]["report_id"]
        assert after[saved_id] | {"report_id": None} == before[saved_id] | {
            "report_id": None
        }


def _run_ids(v2_sessions: sessionmaker[Session]) -> dict[str, set[UUID]]:
    """Return the ID of every run of a report, a budget window or a simulation."""
    with v2_sessions() as session:
        return {
            model.__tablename__: set(session.scalars(select(col(model.id))))
            for model in (ReportRun, BudgetWindowRun, SimulationRun)
        }


def test_moving_a_saved_report_starts_no_run(
    tmp_path: Path,
    v2_owner_sessions: sessionmaker[Session],
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """The service is asked once per report, for a report without a run."""
    runs_before = _run_ids(v2_owner_sessions)

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    assert len(document["user_report_associations"]["moved"]) == 3
    assert _run_ids(v2_owner_sessions) == runs_before
    assert [
        (method, request_path)
        for method, request_path, _body in saved_reports.service.requests
    ] == [("POST", "/reports/without-run")] * 2


def test_a_dry_run_lists_the_saved_reports_a_run_moves_and_sends_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stored_content: Callable[[], StoredContent],
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """It names the API v1 policies whose new copy each would move to."""
    monkeypatch.chdir(tmp_path)
    before = stored_content()

    exit_code, planned = run_paths("--dry-run")

    assert exit_code == 0, planned
    assert stored_content() == before
    assert saved_reports.service.requests == []
    old_copy_id = str(saved_reports.service.catalog.policy_id)
    planned_moves = planned["user_report_associations"]["moved"]
    assert {UUID(row["id"]) for row in planned_moves} == set(saved_reports.without_runs)
    for row in planned_moves:
        assert "report_id" not in row
        assert row["new_copies"] == [
            {
                "old_policy_id": old_copy_id,
                "new_copy_of_api_v1_policy_ids": [
                    SAVED_AND_REPORTED,
                    SAME_CONTENT_OTHER_LABEL,
                ],
            }
        ]

    exit_code, applied = run_paths("--apply")

    assert exit_code == 0, applied
    assert {row["id"] for row in planned_moves} == {
        row["id"] for row in applied["user_report_associations"]["moved"]
    }
    assert (
        planned["user_report_associations"]["left"]
        == applied["user_report_associations"]["left"]
    )


def test_a_saved_report_the_service_does_not_answer_for_moves_in_a_later_run(
    tmp_path: Path,
    stored_content: Callable[[], StoredContent],
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """It is listed and fails the check, and the next run moves it to the new copy."""
    saved_reports.service.unavailable = True

    exit_code, first = run_paths(
        "--apply", "--backup-file", str(tmp_path / "first.jsonl")
    )

    assert exit_code == 1, first
    assert first["closing_check"]["saved_reports_without_runs_on_an_old_copy"] == {
        "failed": 3
    }
    left = {
        UUID(row["id"]): row
        for row in first["user_report_associations"]["left"]
        if row["reason"] == "failed"
    }
    assert left.keys() == set(saved_reports.without_runs)
    assert {row["detail"]["error"] for row in left.values()} == {
        "ReportSubmissionUnavailableError"
    }
    after_first_run = _saved_reports(stored_content)
    saved_reports.service.unavailable = False

    exit_code, second = run_paths(
        "--apply", "--backup-file", str(tmp_path / "second.jsonl")
    )

    assert exit_code == 0, second
    assert second["api_v2_policies"]["new_copies"] == []
    assert {
        UUID(row["id"]) for row in second["user_report_associations"]["moved"]
    } == set(saved_reports.without_runs)
    new_copy_id = str(_new_copy_id(first, SAVED_AND_REPORTED))
    for row in second["user_report_associations"]["moved"]:
        assert row["new_copies"][0]["policy_id"] == new_copy_id
    after = _saved_reports(stored_content)
    for saved_id in saved_reports.without_runs:
        assert after[saved_id]["report_id"] != after_first_run[saved_id]["report_id"]


def test_a_report_with_an_spm_selection_is_left_and_fails_the_check(
    tmp_path: Path,
    v2_owner_sessions: sessionmaker[Session],
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """The simulation service is never sent a report's SPM selection again."""
    with v2_owner_sessions.begin() as session:
        report = session.get_one(Report, saved_reports.economy.report_id)
        report.inputs = {"spm": {"include_childcare": True}}

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 1, document
    check = document["closing_check"]
    assert check["saved_reports_without_runs_on_an_old_copy"] == {
        "definition_not_rebuilt": 2
    }
    assert {
        (UUID(row["id"]), row["detail"])
        for row in document["user_report_associations"]["left"]
        if row["reason"] == "definition_not_rebuilt"
    } == {
        (saved_reports.economy_saved, "spm_selection"),
        (saved_reports.team_saved, "spm_selection"),
    }
    assert [
        UUID(row["id"]) for row in document["user_report_associations"]["moved"]
    ] == [saved_reports.budget_window_saved]


def test_a_run_without_the_simulation_services_settings_writes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stored_content: Callable[[], StoredContent],
    saved_reports: SavedReportRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """A run with a saved report to move stops before it writes anything."""
    monkeypatch.delenv("SIMULATION_ENTRYPOINT_URL")
    before = stored_content()

    with pytest.raises(MissingSettingError, match="SIMULATION_ENTRYPOINT_URL"):
        run_paths("--apply", "--backup-file", str(tmp_path / "backup.jsonl"))

    assert stored_content() == before
    assert saved_reports.service.requests == []
