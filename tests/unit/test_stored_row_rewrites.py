"""The batches, backup file and undo that commands rewriting stored rows share.

They run on an in-memory SQLite copy of API v2's tables. The refusals that need
PostgreSQL's roles are in tests/integration/test_rewrite_stored_policies.py.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import inspect, select

from policyengine_api.data.v2.models import TaxBenefitModel, TaxBenefitModelVersion
from scripts.stored_row_rewrites import (
    BackupFile,
    BackupFileError,
    LeftReason,
    RestoredRows,
    RewriteDatabase,
    backed_up_transaction,
    restore,
    rewrite_in_batches,
)
from tests.fixtures.database_sessions import sqlite_v2_sessions

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

COMMAND = "rename-models"
ENVIRONMENT = {"api_v2": "staging"}
CREATED_AT = datetime(2026, 1, 2, 3, 4, 5)


@pytest.fixture
def sessions() -> Iterator[sessionmaker[Session]]:
    with sqlite_v2_sessions(foreign_keys=True) as v2_sessions:
        yield v2_sessions


@pytest.fixture
def database(sessions: sessionmaker[Session]) -> RewriteDatabase:
    return RewriteDatabase(
        name="api_v2",
        sessions=sessions,
        mapped_class=TaxBenefitModel,
        declares_foreign_keys=True,
    )


@pytest.fixture
def backup_path(tmp_path: Path) -> Path:
    return tmp_path / "backup.jsonl"


def _model(name: str) -> TaxBenefitModel:
    return TaxBenefitModel(
        id=uuid4(), name=name, created_at=CREATED_AT, updated_at=CREATED_AT
    )


def _version(model_id: UUID) -> TaxBenefitModelVersion:
    return TaxBenefitModelVersion(
        id=uuid4(),
        model_id=model_id,
        version="1.0.0",
        current_law_id=1,
        metadata_time_periods=[2026],
        created_at=CREATED_AT,
    )


def _rows(sessions: sessionmaker[Session]) -> dict[str, dict[str, Any]]:
    """Return each stored model's whole content by its name."""
    names = [attribute.key for attribute in inspect(TaxBenefitModel).column_attrs]
    with sessions() as session:
        return {
            row.name: {name: getattr(row, name) for name in names}
            for row in session.scalars(select(TaxBenefitModel))
        }


def _rename(database: RewriteDatabase, backup: BackupFile, old: str, new: str) -> None:
    with backed_up_transaction(database, backup) as changes:
        row = changes.session.scalars(
            select(TaxBenefitModel).where(TaxBenefitModel.name == old)
        ).one()
        assert changes.change(row, name=new)


def _restore(
    backup_path: Path,
    database: RewriteDatabase,
    *,
    command: str = COMMAND,
    environment: Mapping[str, str] = ENVIRONMENT,
) -> RestoredRows:
    return restore(backup_path, [database], command=command, environment=environment)


def _add_model_with_a_version(
    database: RewriteDatabase, backup: BackupFile
) -> TaxBenefitModel:
    with backed_up_transaction(database, backup) as changes:
        model = _model("added")
        changes.session.add(model)
        changes.session.flush()
        version = _version(model.id)
        changes.session.add(version)
        changes.added(model, version)
    return model


def test_restore_gives_a_changed_row_all_its_old_values(
    sessions: sessionmaker[Session], database: RewriteDatabase, backup_path: Path
) -> None:
    """A row changed twice gets its first values back, ``updated_at`` with them."""
    with sessions.begin() as session:
        session.add_all([_model("old"), _model("untouched")])
    before = _rows(sessions)
    with BackupFile(backup_path, command=COMMAND, environment=ENVIRONMENT) as backup:
        _rename(database, backup, "old", "newer")
        _rename(database, backup, "newer", "newest")
    assert _rows(sessions).keys() == {"newest", "untouched"}

    restored = _restore(backup_path, database)

    assert _rows(sessions) == before
    assert restored.put_back == 2
    assert restored.left == []
    assert restored.every_changed_row_is_back


def test_restore_leaves_a_row_that_changed_since(
    sessions: sessionmaker[Session], database: RewriteDatabase, backup_path: Path
) -> None:
    with sessions.begin() as session:
        session.add(_model("old"))
    with BackupFile(backup_path, command=COMMAND, environment=ENVIRONMENT) as backup:
        _rename(database, backup, "old", "new")
    with sessions.begin() as session:
        session.scalars(select(TaxBenefitModel)).one().name = "someone else's"

    restored = _restore(backup_path, database)

    assert _rows(sessions).keys() == {"someone else's"}
    assert [row.reason for row in restored.left] == [LeftReason.CHANGED_SINCE]
    assert not restored.every_changed_row_is_back


def test_restore_deletes_an_added_row_with_its_parts(
    sessions: sessionmaker[Session], database: RewriteDatabase, backup_path: Path
) -> None:
    with BackupFile(backup_path, command=COMMAND, environment=ENVIRONMENT) as backup:
        _add_model_with_a_version(database, backup)

    restored = _restore(backup_path, database)

    assert _rows(sessions) == {}
    assert restored.deleted == 1
    again = _restore(backup_path, database)
    assert (again.deleted, again.already_deleted, again.left) == (0, 1, [])


def test_restore_leaves_an_added_row_that_another_row_refers_to(
    sessions: sessionmaker[Session], database: RewriteDatabase, backup_path: Path
) -> None:
    """The version added with it is no reason to keep it; a later one is."""
    with BackupFile(backup_path, command=COMMAND, environment=ENVIRONMENT) as backup:
        model = _add_model_with_a_version(database, backup)
    later_version = _version(model.id)
    later_version.version = "2.0.0"
    with sessions.begin() as session:
        session.add(later_version)

    restored = _restore(backup_path, database)

    assert _rows(sessions).keys() == {"added"}
    (left,) = restored.left
    assert left.reason is LeftReason.REFERRED_TO
    assert left.detail == {"tax_benefit_model_versions": 1}
    assert left.key == {"id": str(model.id)}
    assert restored.every_changed_row_is_back


def test_restore_leaves_an_added_row_where_references_are_not_declared(
    sessions: sessionmaker[Session], database: RewriteDatabase, backup_path: Path
) -> None:
    """API v1's tables declare none, so nothing can tell that the row is unused."""
    with BackupFile(backup_path, command=COMMAND, environment=ENVIRONMENT) as backup:
        _add_model_with_a_version(database, backup)
    undeclared = RewriteDatabase(
        name=database.name,
        sessions=sessions,
        mapped_class=TaxBenefitModel,
        declares_foreign_keys=False,
    )

    restored = restore(
        backup_path, [undeclared], command=COMMAND, environment=ENVIRONMENT
    )

    assert _rows(sessions).keys() == {"added"}
    assert [row.reason for row in restored.left] == [LeftReason.REFERENCES_UNKNOWN]


def test_nothing_is_committed_that_the_backup_file_does_not_hold(
    sessions: sessionmaker[Session], database: RewriteDatabase, backup_path: Path
) -> None:
    with sessions.begin() as session:
        session.add(_model("old"))
    with BackupFile(backup_path, command=COMMAND, environment=ENVIRONMENT) as backup:
        pass

    with pytest.raises(ValueError, match="closed file"):
        _rename(database, backup, "old", "new")

    assert _rows(sessions).keys() == {"old"}


def test_a_backup_file_is_new_and_only_its_owner_reads_it(backup_path: Path) -> None:
    with BackupFile(backup_path, command=COMMAND, environment=ENVIRONMENT):
        pass

    assert backup_path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        BackupFile(backup_path, command=COMMAND, environment=ENVIRONMENT)


def test_restore_reads_only_its_own_commands_whole_lines(
    sessions: sessionmaker[Session], database: RewriteDatabase, backup_path: Path
) -> None:
    """A line that a stopped run wrote partly belongs to nothing that was committed."""
    with sessions.begin() as session:
        session.add(_model("old"))
    with BackupFile(backup_path, command=COMMAND, environment=ENVIRONMENT) as backup:
        _rename(database, backup, "old", "new")
    with backup_path.open("a", encoding="utf-8") as file:
        file.write('{"database": "api_v2", "tab')

    with pytest.raises(BackupFileError, match="other-command"):
        restore(
            backup_path, [database], command="other-command", environment=ENVIRONMENT
        )
    assert (
        restore(
            backup_path, [database], command=COMMAND, environment=ENVIRONMENT
        ).put_back
        == 1
    )

    backup_path.write_text(json.dumps([1]) + "\n", encoding="utf-8")
    with pytest.raises(BackupFileError):
        _restore(backup_path, database)


def test_a_failed_batch_is_tried_again_one_item_at_a_time() -> None:
    batches: list[Sequence[int]] = []

    def rewrite(batch: Sequence[int]) -> None:
        batches.append(batch)
        if 4 in batch:
            message = "refused"
            raise LookupError(message)

    failed = rewrite_in_batches(
        [1, 2, 3, 4, 5], rewrite, batch_size=2, errors=(LookupError,)
    )

    assert batches == [[1, 2], [3, 4], [3], [4], [5]]
    assert [(failure.item, str(failure.error)) for failure in failed] == [
        (4, "refused")
    ]


def test_restore_refuses_another_environments_file(
    sessions: sessionmaker[Session], database: RewriteDatabase, backup_path: Path
) -> None:
    """Staging holds copies of production's rows, so the keys alone could match."""
    with sessions.begin() as session:
        session.add(_model("old"))
    with BackupFile(backup_path, command=COMMAND, environment=ENVIRONMENT) as backup:
        _rename(database, backup, "old", "new")

    with pytest.raises(BackupFileError, match="staging"):
        _restore(backup_path, database, environment={"api_v2": "production"})

    assert _rows(sessions).keys() == {"new"}


def test_a_json_value_that_python_counts_as_equal_is_written(
    sessions: sessionmaker[Session], database: RewriteDatabase, backup_path: Path
) -> None:
    """Python has ``1 == True == 1.0``, and JSON three different values."""
    model = _model("model")
    version = _version(model.id)
    version.metadata_time_periods = [1, 1]
    with sessions.begin() as session:
        session.add(model)
        session.flush()
        session.add(version)

    def stored_periods() -> str:
        with sessions() as session:
            stored = session.scalars(select(TaxBenefitModelVersion)).one()
            return json.dumps(stored.metadata_time_periods)

    with (
        BackupFile(backup_path, command=COMMAND, environment=ENVIRONMENT) as backup,
        backed_up_transaction(database, backup) as changes,
    ):
        row = changes.session.scalars(select(TaxBenefitModelVersion)).one()
        assert changes.change(row, metadata_time_periods=[True, 1.0])
    assert stored_periods() == "[true, 1.0]"

    restored = _restore(backup_path, database)

    assert restored.put_back == 1
    assert stored_periods() == "[1, 1]"
