"""What a rewrite of stored policies does with rows that change during or after it.

API v1 keeps serving while ``scripts/rewrite_stored_policies.py paths`` runs, so
policies are saved and copied meanwhile. The run itself is in
test_rewrite_stored_policies.py.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import select
from sqlmodel import col

from policyengine_api.data.v1_models import Simulation as V1Simulation
from policyengine_api.data.v2.models import (
    DynamicParameterValue,
    LegacyPolicyMapping,
    UserPolicy,
)
from policyengine_api.utils import hash_object
from scripts.stored_row_rewrites import BackupFileError
from tests.integration.stored_old_path_rows import (
    NO_OLD_PATH,
    OLD_ADDITIONAL_RATE_POLICY,
    SAVED_AND_REPORTED,
    V1_REPORT_ID,
    WITHOUT_A_COPY,
    StoredRows,
    add_v1_policy,
    add_v2_policy,
    store_policies_under_old_paths,
)
from tests.integration.stored_policy_rewrite_runs import (
    add_first_copy,
    after_step,
    copies_mapped,
    once_during_the_copies,
    paths_runner,
    refused_updates,
    save_policy,
    saved_policy_ids,
    v1_policies,
)
from tests.integration.stored_policy_rewrite_support import (
    ADDITIONAL_RATE,
    FIRST_PERIOD,
    INCOME_ELASTICITY,
    MAIN_RATE,
    OLD_ADDITIONAL_RATE,
    OLD_INCOME_ELASTICITY,
    OLD_MAIN_RATE,
    StoredCatalog,
    emptied_v1_sessions,
    uk_catalog_in,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from uuid import UUID

    from sqlalchemy.orm import Session as OrmSession
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.conftest import ManagedV2Roles

    CommandRun = tuple[int, dict[str, Any]]

# The API v1 ID of a policy that a test adds to the stored ones.
ADDED_POLICY = 20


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


def test_a_policy_saved_while_its_copy_is_made_moves_too(
    tmp_path: Path,
    runtime_sessions: sessionmaker[Session],
    stored_rows: StoredRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """A save that read the mapping before the run changed it names the old copy."""
    saved_ids: list[UUID] = []

    def save_the_old_copy() -> None:
        saved_ids.append(
            save_policy(
                runtime_sessions,
                stored_rows.copies[SAVED_AND_REPORTED].policy_id,
                owned_as=stored_rows.saved_by_legacy_id,
                legacy_policy_id=SAVED_AND_REPORTED,
            )
        )

    with once_during_the_copies(save_the_old_copy):
        exit_code, document = run_paths(
            "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
        )

    assert exit_code == 0, document
    new_copy_id = copies_mapped(runtime_sessions)[SAVED_AND_REPORTED][0]
    assert saved_policy_ids(runtime_sessions)[saved_ids[0]] == new_copy_id
    assert str(saved_ids[0]) in document["user_policies"]["moved"]["ids"]


def test_a_later_run_moves_a_policy_that_an_earlier_one_did_not_reach(
    tmp_path: Path,
    runtime_sessions: sessionmaker[Session],
    stored_rows: StoredRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """It moves to the copy that its API v1 policy's mapping names by then.

    A saved policy whose owner has since chosen another policy's old copy
    keeps it: that copy's values aren't those of its own API v1 policy.
    """
    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "first.jsonl")
    )
    assert exit_code == 0, document
    old_copy_id = stored_rows.copies[SAVED_AND_REPORTED].policy_id
    not_reached, of_another_policy = (
        save_policy(
            runtime_sessions,
            old_copy_id,
            owned_as=stored_rows.saved_by_legacy_id,
            legacy_policy_id=legacy_policy_id,
        )
        for legacy_policy_id in (SAVED_AND_REPORTED, OLD_ADDITIONAL_RATE_POLICY)
    )
    _, planned = run_paths("--dry-run")

    second_backup_file = str(tmp_path / "second.jsonl")
    exit_code, document = run_paths("--apply", "--backup-file", second_backup_file)

    assert exit_code == 0, document
    assert document["user_policies"] == planned["user_policies"]
    assert document["user_policies"]["moved"]["ids"] == [str(not_reached)]
    saved = saved_policy_ids(runtime_sessions)
    assert saved[not_reached] == copies_mapped(runtime_sessions)[SAVED_AND_REPORTED][0]
    assert saved[of_another_policy] == old_copy_id

    exit_code, document = run_paths("--restore", second_backup_file)
    assert exit_code == 0, document
    assert saved_policy_ids(runtime_sessions)[not_reached] == old_copy_id


def test_a_saved_policy_that_cannot_move_is_listed_and_fails_the_check(
    tmp_path: Path,
    runtime_sessions: sessionmaker[Session],
    stored_rows: StoredRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "first.jsonl")
    )
    assert exit_code == 0, document
    saved_id = save_policy(
        runtime_sessions,
        stored_rows.copies[SAVED_AND_REPORTED].policy_id,
        owned_as=stored_rows.saved_by_legacy_id,
        legacy_policy_id=SAVED_AND_REPORTED,
    )

    with refused_updates(UserPolicy):
        exit_code, document = run_paths(
            "--apply", "--backup-file", str(tmp_path / "second.jsonl")
        )

    assert exit_code == 1
    assert document["closing_check"]["passed"] is False
    assert document["user_policies"]["moved"] == {"count": 0, "ids": []}
    (left,) = [
        row for row in document["user_policies"]["left"] if row["id"] == str(saved_id)
    ]
    assert left["reason"] == "failed"
    assert left["error"] == "OperationalError"


def test_an_old_copy_that_another_person_saves_meanwhile_passes_the_check(
    tmp_path: Path,
    runtime_sessions: sessionmaker[Session],
    stored_rows: StoredRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """It belongs to no API v1 policy, so it is one that a run leaves."""
    old_copy_id = stored_rows.copies[SAVED_AND_REPORTED].policy_id

    def save_the_old_copy() -> None:
        save_policy(
            runtime_sessions, old_copy_id, owned_as=stored_rows.saved_without_v1
        )

    _, planned = run_paths("--dry-run")
    with once_during_the_copies(save_the_old_copy):
        exit_code, document = run_paths(
            "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
        )

    assert exit_code == 0, document
    left_before = Counter(row["reason"] for row in planned["user_policies"]["left"])
    assert document["closing_check"]["still_naming_an_old_path"]["user_policies"] == (
        left_before + Counter(["not_of_the_copys_api_v1_policy"])
    )


@pytest.mark.usefixtures("stored_rows")
def test_a_policy_whose_mapping_is_deleted_meanwhile_fails_the_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    v2_owner_sessions: sessionmaker[Session],
    run_paths: Callable[..., CommandRun],
) -> None:
    """Its copy can't be made, and it has no mapping left to check."""

    def delete_the_mapping() -> None:
        with v2_owner_sessions.begin() as session:
            session.delete(
                session.scalars(
                    select(LegacyPolicyMapping).where(
                        col(LegacyPolicyMapping.legacy_policy_id)
                        == OLD_ADDITIONAL_RATE_POLICY
                    )
                ).one()
            )

    after_step(monkeypatch, "rewrite_v1_paths", delete_the_mapping)
    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 1
    assert document["closing_check"]["passed"] is False
    assert document["closing_check"]["mappings"]["wrong"] == []


def test_a_mapping_that_names_its_old_copy_again_fails_the_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    runtime_sessions: sessionmaker[Session],
    stored_rows: StoredRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """The old copy sets the policy's values, but under the old name."""

    def name_the_old_copy() -> None:
        with runtime_sessions.begin() as session:
            session.scalars(
                select(LegacyPolicyMapping).where(
                    col(LegacyPolicyMapping.legacy_policy_id)
                    == OLD_ADDITIONAL_RATE_POLICY
                )
            ).one().policy_id = stored_rows.copies[OLD_ADDITIONAL_RATE_POLICY].policy_id

    after_step(monkeypatch, "_copies", name_the_old_copy)
    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 1
    assert document["closing_check"]["mappings"]["wrong"] == [
        {"api_v1_policy_id": OLD_ADDITIONAL_RATE_POLICY, "problem": "values"}
    ]


@pytest.mark.usefixtures("stored_rows")
def test_a_first_copy_made_during_the_run_gets_the_new_hash(  # noqa: PLR0913  # both databases' fixtures
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    policy_sessions: sessionmaker[OrmSession],
    v2_owner_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    run_paths: Callable[..., CommandRun],
) -> None:
    """The request that made it had read the policy before it was rewritten."""
    old_hash = v1_policies(policy_sessions)[WITHOUT_A_COPY][1]
    after_step(
        monkeypatch,
        "rewrite_v1_paths",
        lambda: add_first_copy(v2_owner_sessions, uk_catalog, old_hash),
    )

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    new_hash = v1_policies(policy_sessions)[WITHOUT_A_COPY][1]
    assert copies_mapped(v2_owner_sessions)[WITHOUT_A_COPY][2] == new_hash
    assert WITHOUT_A_COPY in document["legacy_policy_mappings"]["new_hash"]["ids"]


@pytest.mark.usefixtures("stored_rows")
def test_the_undo_lists_a_first_copy_made_after_the_run(
    tmp_path: Path,
    policy_sessions: sessionmaker[OrmSession],
    v2_owner_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    run_paths: Callable[..., CommandRun],
) -> None:
    """The backup file doesn't have its mapping, which keeps the new hash."""
    backup_file = str(tmp_path / "backup.jsonl")
    exit_code, document = run_paths("--apply", "--backup-file", backup_file)
    assert exit_code == 0, document
    new_hash = v1_policies(policy_sessions)[WITHOUT_A_COPY][1]
    add_first_copy(v2_owner_sessions, uk_catalog, new_hash)

    exit_code, document = run_paths("--restore", backup_file)

    assert exit_code == 0, document
    assert document["mappings_with_another_hash"] == {
        "count": 1,
        "ids": [WITHOUT_A_COPY],
    }


@pytest.mark.usefixtures("stored_rows")
def test_a_report_that_changes_its_policy_fails_the_check(
    tmp_path: Path,
    policy_sessions: sessionmaker[OrmSession],
    run_paths: Callable[..., CommandRun],
) -> None:
    def change_the_report() -> None:
        with policy_sessions.begin() as session:
            session.scalars(select(V1Simulation)).one().policy_id = NO_OLD_PATH

    with once_during_the_copies(change_the_report):
        exit_code, document = run_paths(
            "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
        )

    assert exit_code == 1
    assert document["closing_check"]["passed"] is False
    assert document["closing_check"]["records_by_policy"]["api_v1_reports"][
        "changed_policy"
    ] == [V1_REPORT_ID]


@pytest.mark.usefixtures("stored_rows")
def test_a_policy_stored_under_an_old_path_meanwhile_fails_the_check(
    tmp_path: Path,
    policy_sessions: sessionmaker[OrmSession],
    run_paths: Callable[..., CommandRun],
) -> None:
    """Only a version of API v1 without the renaming create routes stores one."""
    policy_id = 21

    def store_an_old_path() -> None:
        with policy_sessions.begin() as session:
            add_v1_policy(session, policy_id, {OLD_MAIN_RATE: {FIRST_PERIOD: 0.5}})

    with once_during_the_copies(store_an_old_path):
        exit_code, document = run_paths(
            "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
        )

    assert exit_code == 1
    closing_check = document["closing_check"]
    assert closing_check["passed"] is False
    assert closing_check["still_naming_an_old_path"]["api_v1_policies"] == {
        "conflicting_values": 1,
        "unexpected": 1,
    }
    assert closing_check["unexpected"] == {
        "api_v1_policies": [policy_id],
        "api_v2_policies": [],
        "user_policies": [],
    }


def test_a_policy_saved_after_the_last_step_fails_the_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    runtime_sessions: sessionmaker[Session],
    stored_rows: StoredRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """The check names it, and the next run moves it."""
    saved_ids: list[UUID] = []

    def save_the_old_copy() -> None:
        saved_ids.append(
            save_policy(
                runtime_sessions,
                stored_rows.copies[SAVED_AND_REPORTED].policy_id,
                owned_as=stored_rows.saved_by_legacy_id,
                legacy_policy_id=SAVED_AND_REPORTED,
            )
        )

    with monkeypatch.context() as during_the_run:
        after_step(
            during_the_run, "_move_saved_policies_left_behind", save_the_old_copy
        )
        exit_code, document = run_paths(
            "--apply", "--backup-file", str(tmp_path / "first.jsonl")
        )

    assert exit_code == 1
    assert document["closing_check"]["unexpected"] == {
        "api_v1_policies": [],
        "api_v2_policies": [],
        "user_policies": [str(saved_ids[0])],
    }

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "second.jsonl")
    )
    assert exit_code == 0, document
    assert document["user_policies"]["moved"]["ids"] == [str(saved_ids[0])]


def test_a_saved_policy_that_its_owner_changes_meanwhile_keeps_the_change(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    runtime_sessions: sessionmaker[Session],
    stored_rows: StoredRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """The run has read that it names the old copy, and hasn't moved it yet."""
    chosen_policy_id = stored_rows.copies[NO_OLD_PATH].policy_id

    def choose_another_policy() -> None:
        with runtime_sessions.begin() as session:
            session.get_one(
                UserPolicy, stored_rows.saved_by_legacy_id
            ).policy_id = chosen_policy_id

    after_step(monkeypatch, "read_saved_policies", choose_another_policy)
    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    saved = saved_policy_ids(runtime_sessions)
    assert saved[stored_rows.saved_by_legacy_id] == chosen_policy_id
    assert (
        str(stored_rows.saved_by_legacy_id)
        not in document["user_policies"]["moved"]["ids"]
    )


def _save_a_policy_with_both_names(
    v2_owner_sessions: sessionmaker[Session],
    catalog: StoredCatalog,
    stored_rows: StoredRows,
) -> UUID:
    """Save, for OLD_ADDITIONAL_RATE_POLICY, a policy that isn't its copy.

    It sets that policy's value under both names, so it is another policy with
    an old path and the same values.
    """
    value = {FIRST_PERIOD: 0.03}
    with v2_owner_sessions.begin() as session:
        policy_id = add_v2_policy(
            session, catalog, {OLD_ADDITIONAL_RATE: value, ADDITIONAL_RATE: value}
        )
    return save_policy(
        v2_owner_sessions,
        policy_id,
        owned_as=stored_rows.saved_by_legacy_id,
        legacy_policy_id=OLD_ADDITIONAL_RATE_POLICY,
    )


def test_a_dry_run_lists_a_saved_policy_that_names_another_old_copy(
    tmp_path: Path,
    v2_owner_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    stored_rows: StoredRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """It moves once its own API v1 policy has a new copy, in the same run."""
    saved_id = _save_a_policy_with_both_names(
        v2_owner_sessions, uk_catalog, stored_rows
    )

    _, planned = run_paths("--dry-run")
    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
    )

    assert exit_code == 0, document
    assert str(saved_id) in document["user_policies"]["moved"]["ids"]
    assert planned["user_policies"] == document["user_policies"]


def test_a_saved_policy_stays_when_its_policys_new_copy_fails(
    tmp_path: Path,
    v2_owner_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    stored_rows: StoredRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """Its API v1 policy still has the old copy, which is no better to name."""
    saved_id = _save_a_policy_with_both_names(
        v2_owner_sessions, uk_catalog, stored_rows
    )
    saved_before = saved_policy_ids(v2_owner_sessions)[saved_id]
    old_copy_id = stored_rows.copies[OLD_ADDITIONAL_RATE_POLICY].policy_id

    with refused_updates(
        LegacyPolicyMapping,
        lambda mapping: (
            mapping.legacy_policy_id == OLD_ADDITIONAL_RATE_POLICY
            and mapping.policy_id != old_copy_id
        ),
    ):
        exit_code, document = run_paths(
            "--apply", "--backup-file", str(tmp_path / "backup.jsonl")
        )

    assert exit_code == 1
    assert (
        copies_mapped(v2_owner_sessions)[OLD_ADDITIONAL_RATE_POLICY][0] == old_copy_id
    )
    assert saved_policy_ids(v2_owner_sessions)[saved_id] == saved_before
    assert str(saved_id) not in document["user_policies"]["moved"]["ids"]


def _add_policy_and_copy(
    policy_sessions: sessionmaker[OrmSession],
    v2_owner_sessions: sessionmaker[Session],
    catalog: StoredCatalog,
    policy_json: dict[str, dict[str, float]],
    copied_names: tuple[str, ...],
) -> UUID:
    """Store ADDED_POLICY and its old copy, which has only these parameters."""
    with policy_sessions.begin() as session:
        add_v1_policy(session, ADDED_POLICY, policy_json)
    with v2_owner_sessions.begin() as session:
        copy_id = add_v2_policy(
            session, catalog, {name: policy_json[name] for name in copied_names}
        )
        session.add(
            LegacyPolicyMapping(
                country_id="uk",
                legacy_policy_id=ADDED_POLICY,
                policy_id=copy_id,
                source_policy_hash=hash_object(policy_json),
            )
        )
    return copy_id


def test_a_policy_saved_meanwhile_moves_when_its_two_names_were_merged(  # noqa: PLR0913  # both databases' fixtures
    tmp_path: Path,
    policy_sessions: sessionmaker[OrmSession],
    v2_owner_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    stored_rows: StoredRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """The old copy has the shorter period, which the merge left out."""
    old_copy_id = _add_policy_and_copy(
        policy_sessions,
        v2_owner_sessions,
        uk_catalog,
        {
            OLD_MAIN_RATE: {FIRST_PERIOD: 0.5},
            MAIN_RATE: {"2026-01-01.2100-12-31": 0.5},
        },
        (OLD_MAIN_RATE, MAIN_RATE),
    )
    saved_ids: list[UUID] = []

    def save_the_old_copy() -> None:
        saved_ids.append(
            save_policy(
                v2_owner_sessions,
                old_copy_id,
                owned_as=stored_rows.saved_by_legacy_id,
                legacy_policy_id=ADDED_POLICY,
            )
        )

    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "first.jsonl")
    )
    assert exit_code == 0, document
    save_the_old_copy()
    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "second.jsonl")
    )

    assert exit_code == 0, document
    new_copy_id = copies_mapped(v2_owner_sessions)[ADDED_POLICY][0]
    assert new_copy_id != old_copy_id
    assert saved_policy_ids(v2_owner_sessions)[saved_ids[0]] == new_copy_id


def test_a_new_copy_has_its_policys_dynamic(  # noqa: PLR0913  # both databases' fixtures
    tmp_path: Path,
    policy_sessions: sessionmaker[OrmSession],
    v2_owner_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    stored_rows: StoredRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """The old copy was made before copies had one.

    A saved policy that the first run didn't reach moves in the second, which
    compares the old copy with the policy's values, the dynamic's included. The
    undo takes the mapping's dynamic away again.
    """
    old_copy_id = _add_policy_and_copy(
        policy_sessions,
        v2_owner_sessions,
        uk_catalog,
        {
            OLD_MAIN_RATE: {FIRST_PERIOD: 0.6},
            OLD_INCOME_ELASTICITY: {FIRST_PERIOD: -0.07},
        },
        (OLD_MAIN_RATE,),
    )
    first_backup_file = str(tmp_path / "first.jsonl")

    exit_code, document = run_paths("--apply", "--backup-file", first_backup_file)

    assert exit_code == 0, document
    new_copy_id, dynamic_id, _ = copies_mapped(v2_owner_sessions)[ADDED_POLICY]
    with v2_owner_sessions() as session:
        values = session.scalars(
            select(DynamicParameterValue).where(
                col(DynamicParameterValue.dynamic_id) == dynamic_id
            )
        ).all()
        assert [(value.dynamic_parameter_id, value.value_json) for value in values] == [
            (uk_catalog.parameter_ids[INCOME_ELASTICITY], -0.07)
        ]

    saved_id = save_policy(
        v2_owner_sessions,
        old_copy_id,
        owned_as=stored_rows.saved_by_legacy_id,
        legacy_policy_id=ADDED_POLICY,
    )
    second_backup_file = str(tmp_path / "second.jsonl")
    exit_code, document = run_paths("--apply", "--backup-file", second_backup_file)
    assert exit_code == 0, document
    assert saved_policy_ids(v2_owner_sessions)[saved_id] == new_copy_id

    for backup_file in (second_backup_file, first_backup_file):
        exit_code, document = run_paths("--restore", backup_file)
        assert exit_code == 0, document
    assert copies_mapped(v2_owner_sessions)[ADDED_POLICY][:2] == (old_copy_id, None)
    assert {
        "database": "api_v2",
        "table": "dynamics",
        "key": {"id": str(dynamic_id)},
        "change": "added",
        "reason": "role_may_not_delete",
    } in document["left"]


@pytest.mark.usefixtures("stored_rows")
def test_a_dry_run_after_an_undo_lists_only_the_hashes_a_run_writes(
    tmp_path: Path,
    policy_sessions: sessionmaker[OrmSession],
    v2_owner_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    run_paths: Callable[..., CommandRun],
) -> None:
    """A policy first copied after the undone run has its new hash already."""
    backup_file = str(tmp_path / "first.jsonl")
    exit_code, document = run_paths("--apply", "--backup-file", backup_file)
    assert exit_code == 0, document
    new_hash = v1_policies(policy_sessions)[WITHOUT_A_COPY][1]
    add_first_copy(v2_owner_sessions, uk_catalog, new_hash)
    exit_code, document = run_paths("--restore", backup_file)
    assert exit_code == 0, document

    _, planned = run_paths("--dry-run")
    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "second.jsonl")
    )

    assert exit_code == 0, document
    assert planned["legacy_policy_mappings"] == document["legacy_policy_mappings"]
    assert WITHOUT_A_COPY not in document["legacy_policy_mappings"]["new_hash"]["ids"]


def test_the_undo_lists_a_new_copy_saved_after_the_run(
    tmp_path: Path,
    runtime_sessions: sessionmaker[Session],
    stored_rows: StoredRows,
    run_paths: Callable[..., CommandRun],
) -> None:
    """It names the new copy, and its API v1 policy's mapping the old one again."""
    backup_file = str(tmp_path / "first.jsonl")
    exit_code, document = run_paths("--apply", "--backup-file", backup_file)
    assert exit_code == 0, document
    saved_id = save_policy(
        runtime_sessions,
        copies_mapped(runtime_sessions)[SAVED_AND_REPORTED][0],
        owned_as=stored_rows.saved_by_legacy_id,
        legacy_policy_id=SAVED_AND_REPORTED,
    )

    exit_code, document = run_paths("--restore", backup_file)

    assert exit_code == 0, document
    assert document["saved_policies_on_another_copy"] == {
        "count": 1,
        "ids": [str(saved_id)],
    }

    # A later run gives the API v1 policy that copy again.
    exit_code, document = run_paths(
        "--apply", "--backup-file", str(tmp_path / "second.jsonl")
    )
    assert exit_code == 0, document
    assert (
        saved_policy_ids(runtime_sessions)[saved_id]
        == copies_mapped(runtime_sessions)[SAVED_AND_REPORTED][0]
    )


@pytest.mark.usefixtures("stored_rows")
def test_the_undo_refuses_a_file_from_another_api_v1_database(
    tmp_path: Path,
    policy_sessions: sessionmaker[OrmSession],
    run_paths: Callable[..., CommandRun],
) -> None:
    """One API's settings can be staging's while the other's are production's."""
    backup_file = str(tmp_path / "backup.jsonl")
    exit_code, document = run_paths("--apply", "--backup-file", backup_file)
    assert exit_code == 0, document
    after_the_run = v1_policies(policy_sessions)

    with pytest.raises(BackupFileError, match="another instance"):
        run_paths("--restore", backup_file, api_v1_instance="another instance")

    assert v1_policies(policy_sessions) == after_the_run
