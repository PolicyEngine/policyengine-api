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
from policyengine_api.data.v2.models import LegacyPolicyMapping, UserPolicy
from tests.integration.stored_old_path_rows import (
    NO_OLD_PATH,
    OLD_ADDITIONAL_RATE_POLICY,
    SAVED_AND_REPORTED,
    V1_REPORT_ID,
    WITHOUT_A_COPY,
    StoredRows,
    add_v1_policy,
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
    FIRST_PERIOD,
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
