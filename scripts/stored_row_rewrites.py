"""Change stored rows in batches, with a backup file that can undo the changes.

For commands that rewrite rows in any table of either API's database, such as
``rewrite_stored_policies.py``. A command describes each database it writes
(``RewriteDatabase``), opens one backup file (``BackupFile``), and changes and
adds rows only inside ``backed_up_transaction``:

- ``RowChanges.change`` sets columns of a row, its primary key's included.
  It keeps a column that the database updates by itself, such as
  ``updated_at``, as it was, so undoing gives the same row.
- ``RowChanges.added`` names a row the transaction inserted, with the rows
  that are parts of it, such as a policy and its parameter values.
- Before the transaction commits, the file holds the whole old row, the new
  values and both keys of every row it changed, and the key of every row it
  added, and is flushed to disk. So everything committed is in the file, and
  a row in the file may still have its old content, when the commit failed.

``rewrite_in_batches`` gives a function a batch of items at a time, and when
a batch fails, each of its items on its own, so one bad row doesn't stop the
others.

``restore`` reads the file from its end to its start and undoes each entry.
It puts back a changed row only if the row still has the values the command
gave it, and deletes an added row only if nothing else refers to it and the
role it runs as may delete it. It lists every row it leaves, with a reason.
Running it twice changes nothing more.
"""

from __future__ import annotations

import copy
import json
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum, StrEnum
from functools import partial
from typing import TYPE_CHECKING, Any, Self, TypeVar
from uuid import UUID

from sqlalchemy import TypeDecorator, delete, func, inspect, select, tuple_
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.orm.attributes import flag_modified

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
    from pathlib import Path
    from types import TracebackType

    from sqlalchemy.orm import Session, sessionmaker

BATCH_SIZE = 200
BACKUP_FORMAT = 1
# PostgreSQL's code for a statement the role holds no privilege for.
INSUFFICIENT_PRIVILEGE = "42501"

ItemT = TypeVar("ItemT")


class BackupFileError(ValueError):
    """A backup file can't be used.

    It isn't one, or is another command's or another environment's.
    """


@dataclass(frozen=True)
class RewriteDatabase:
    """One database a command rewrites, under the name its backup file uses.

    ``mapped_class`` is any mapped class of the database, whose registry holds
    the others. ``declares_foreign_keys`` says whether the mapped classes
    declare which columns refer to which rows. Without them, ``restore`` can't
    tell whether an added row is in use, so it leaves the row.
    """

    name: str
    sessions: sessionmaker[Any]
    mapped_class: type[Any]
    declares_foreign_keys: bool

    def models(self) -> dict[str, type[Any]]:
        """Return the database's mapped classes by table name."""
        return {
            mapper.class_.__tablename__: mapper.class_
            for mapper in inspect(self.mapped_class).registry.mappers
        }


def _columns(model: type[Any]) -> dict[str, Any]:
    """Return the model's columns by the name of the attribute that holds each."""
    return {
        attribute.key: attribute.columns[0] for attribute in inspect(model).column_attrs
    }


def _key_names(model: type[Any]) -> list[str]:
    """Return the attributes that hold the primary key, in the key's order."""
    mapper = inspect(model)
    return [mapper.get_property_by_column(column).key for column in mapper.primary_key]


def _to_json(value: object) -> object:
    """Return a column's value as JSON holds it; ``_from_json`` reads it back."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, (UUID, Decimal)):
        return str(value)
    return value


def _from_json(model: type[Any], name: str, value: Any) -> Any:  # noqa: ANN401  # a column's value of any type
    """Return a stored value as the model's attribute ``name`` holds it."""
    if value is None:
        return None
    column_type = _columns(model)[name].type
    if isinstance(column_type, TypeDecorator):
        # SQLModel's text columns wrap SQLAlchemy's type, which knows its values'.
        column_type = column_type.impl_instance
    python_type = column_type.python_type
    if python_type in {date, datetime}:
        return python_type.fromisoformat(value)
    if python_type in {UUID, Decimal} or issubclass(python_type, Enum):
        return python_type(value)
    return value


def _content(row: object) -> dict[str, object]:
    return {name: _to_json(getattr(row, name)) for name in _columns(type(row))}


def _key(row: object) -> dict[str, object]:
    return {name: _to_json(getattr(row, name)) for name in _key_names(type(row))}


def _same(first: object, second: object) -> bool:
    """Compare two values as JSON writes them, so ``1`` and ``True`` differ."""
    return json.dumps(_to_json(first), sort_keys=True) == json.dumps(
        _to_json(second), sort_keys=True
    )


def _set_values(row: object, values: dict[str, Any]) -> None:
    """Set the row's columns, and keep those the database would update by itself.

    SQLAlchemy leaves out of its UPDATE a column whose new value Python counts
    as equal, such as ``True`` for ``1``, unless it is marked. A marked key
    column would lose its old value, by which the UPDATE finds the row.
    """
    key_names = _key_names(type(row))
    for name, value in values.items():
        setattr(row, name, value)
    for name, column in _columns(type(row)).items():
        if name not in key_names and (name in values or column.onupdate is not None):
            flag_modified(row, name)


def _header(command: str, environment: Mapping[str, str]) -> dict[str, Any]:
    """Return the first line of a run's backup file."""
    return {
        "command": command,
        "environment": dict(environment),
        "format": BACKUP_FORMAT,
    }


class BackupFile:
    """The file ``restore`` undoes a run from: one JSON document on each line.

    The first names the command, and the ``environment`` it ran in: whatever
    names each of its databases, such as ``{"api_v2": "staging"}``.
    The file is created by the run, never written over, and only its owner can
    read it, since it holds stored rows.
    """

    def __init__(
        self, path: Path, *, command: str, environment: Mapping[str, str]
    ) -> None:
        """Create the file at ``path``; raise FileExistsError if there is one."""
        self.path = path
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        self._file = os.fdopen(descriptor, "w", encoding="utf-8")
        self.write([_header(command, environment)])

    def __enter__(self) -> Self:
        """Return the open file."""
        return self

    def __exit__(
        self,
        _error_type: type[BaseException] | None,
        _error: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        """Close the file, and keep it."""
        self._file.close()

    def write(self, entries: Iterable[dict[str, Any]]) -> None:
        """Add the entries, and return once they are on disk."""
        self._file.writelines(f"{json.dumps(entry)}\n" for entry in entries)
        self._file.flush()
        os.fsync(self._file.fileno())


@dataclass
class _ChangedRow:
    row: Any
    old_key: dict[str, object]
    old_content: dict[str, object]
    changed_names: set[str]


@dataclass(frozen=True)
class _AddedRow:
    row: Any
    parts: tuple[Any, ...]


@dataclass
class RowChanges:
    """The rows one transaction changes and adds, through its ``session``."""

    session: Session
    _rows: list[_ChangedRow | _AddedRow] = field(default_factory=list)

    def change(self, row: object, **values: object) -> bool:
        """Set columns of a row the session loaded; return whether any differs."""
        changed = {
            name: value
            for name, value in values.items()
            if not _same(getattr(row, name), value)
        }
        if not changed:
            return False
        earlier = next(
            (
                entry
                for entry in self._rows
                if isinstance(entry, _ChangedRow) and entry.row is row
            ),
            None,
        )
        if earlier is None:
            self._rows.append(
                _ChangedRow(
                    row=row,
                    old_key=_key(row),
                    old_content=copy.deepcopy(_content(row)),
                    changed_names=set(changed),
                )
            )
        else:
            earlier.changed_names |= set(changed)
        _set_values(row, changed)
        return True

    def added(self, row: object, *parts: object) -> None:
        """Name a row this transaction inserted, and the rows that are parts of it.

        Undoing deletes the parts only together with the row.
        """
        self._rows.append(_AddedRow(row, parts))

    def _read_changed_rows_again(self) -> None:
        """Load the changed rows as the database holds them now.

        MySQL can write a JSON number another way than it was sent.
        """
        rows_by_model: dict[type[Any], list[Any]] = {}
        for entry in self._rows:
            if isinstance(entry, _ChangedRow):
                rows_by_model.setdefault(type(entry.row), []).append(entry.row)
        for model, rows in rows_by_model.items():
            names = _key_names(model)
            keys = [tuple(getattr(row, name) for name in names) for row in rows]
            self.session.scalars(
                select(model)
                .where(tuple_(*(getattr(model, name) for name in names)).in_(keys))
                .execution_options(populate_existing=True)
            ).all()

    def backup_entries(self, database_name: str) -> list[dict[str, Any]]:
        """Send the changes to the database, and return their backup entries."""
        self.session.flush()
        self._read_changed_rows_again()
        entries: list[dict[str, Any]] = []
        for entry in self._rows:
            described: dict[str, Any] = {
                "database": database_name,
                "table": type(entry.row).__tablename__,
                "key": _key(entry.row),
            }
            if isinstance(entry, _AddedRow):
                parts = [
                    {"table": type(part).__tablename__, "key": _key(part)}
                    for part in entry.parts
                ]
                entries.append({**described, "change": "added", "parts": parts})
                continue
            new_content = _content(entry.row)
            entries.append(
                {
                    **described,
                    "change": "changed",
                    "old_key": entry.old_key,
                    "old_row": entry.old_content,
                    "new_values": {
                        name: new_content[name] for name in sorted(entry.changed_names)
                    },
                }
            )
        return entries


@contextmanager
def backed_up_transaction(
    database: RewriteDatabase, backup: BackupFile
) -> Iterator[RowChanges]:
    """Run one transaction whose changes are in the backup file before it commits.

    It commits when the block ends, and rolls back when the block, the changes
    or the file raises.
    """
    with database.sessions.begin() as session:
        changes = RowChanges(session)
        yield changes
        backup.write(changes.backup_entries(database.name))


@dataclass(frozen=True)
class FailedItem:
    """An item whose rewrite raised, and the error."""

    item: Any
    error: Exception


def rewrite_in_batches(
    items: Sequence[ItemT],
    rewrite: Callable[[Sequence[ItemT]], None],
    *,
    batch_size: int = BATCH_SIZE,
    errors: tuple[type[Exception], ...] = (SQLAlchemyError,),
) -> list[FailedItem]:
    """Call ``rewrite`` with each batch, and return the items that failed.

    ``rewrite`` works in one transaction, and must change nothing for an item
    that is already rewritten. When a batch raises one of ``errors``, each of
    its items is given to ``rewrite`` on its own.
    """

    def failure(batch: Sequence[ItemT]) -> Exception | None:
        try:
            rewrite(batch)
        except errors as error:
            return error
        return None

    failed: list[FailedItem] = []
    for start in range(0, len(items), batch_size):
        batch = items[start : start + batch_size]
        batch_error = failure(batch)
        if batch_error is None:
            continue
        if len(batch) == 1:
            failed.append(FailedItem(batch[0], batch_error))
            continue
        failed.extend(
            FailedItem(item, item_error)
            for item in batch
            if (item_error := failure([item])) is not None
        )
    return failed


class LeftReason(StrEnum):
    """Why ``restore`` left a row as it is."""

    CHANGED_SINCE = "changed_since"
    MISSING = "missing"
    REFERRED_TO = "referred_to"
    REFERENCES_UNKNOWN = "references_unknown"
    ROLE_MAY_NOT_DELETE = "role_may_not_delete"
    FAILED = "failed"


@dataclass(frozen=True)
class LeftRow:
    """A row ``restore`` left, and why.

    ``detail`` says more where there is more to say: how many rows of which
    tables refer to an added row, or the class of the error that stopped it.
    """

    database: str
    table_name: str
    key: dict[str, Any]
    change: str
    reason: LeftReason
    detail: dict[str, int] | str | None = None


@dataclass
class RestoredRows:
    """What ``restore`` did: rows put back, rows deleted, and rows it left."""

    put_back: int = 0
    already_put_back: int = 0
    deleted: int = 0
    already_deleted: int = 0
    left: list[LeftRow] = field(default_factory=list)

    @property
    def every_changed_row_is_back(self) -> bool:
        """Whether no row the command changed still has other values."""
        return all(row.change == "added" for row in self.left)

    def add(self, other: RestoredRows) -> None:
        """Count another part of the same run."""
        self.put_back += other.put_back
        self.already_put_back += other.already_put_back
        self.deleted += other.deleted
        self.already_deleted += other.already_deleted
        self.left.extend(other.left)


def _read_backup(
    path: Path, *, command: str, environment: Mapping[str, str]
) -> list[dict[str, Any]]:
    """Return the file's entries, in the order they were written.

    A last line that was only partly written is left out: its transaction
    didn't commit, since that waits for the whole of it.
    """
    lines = path.read_text(encoding="utf-8").split("\n")
    whole_lines = [line for line in lines[:-1] if line]
    try:
        header, *entries = (json.loads(line) for line in whole_lines)
    except ValueError as error:
        msg = f"{path} is not a backup file"
        raise BackupFileError(msg) from error
    expected_header = _header(command, environment)
    if header != expected_header:
        msg = f"{path} starts with {header}, not with {expected_header}"
        raise BackupFileError(msg)
    return entries


def _load(session: Session, model: type[Any], key: dict[str, Any]) -> Any | None:  # noqa: ANN401  # a row of any mapped class
    """Lock and return the row with this key, or None."""
    return session.get(
        model,
        tuple(_from_json(model, name, key[name]) for name in _key_names(model)),
        with_for_update=True,
        populate_existing=True,
    )


def _left(
    entry: dict[str, Any],
    reason: LeftReason,
    detail: dict[str, int] | str | None = None,
) -> RestoredRows:
    return RestoredRows(
        left=[
            LeftRow(
                database=entry["database"],
                table_name=entry["table"],
                key=entry["key"],
                change=entry["change"],
                reason=reason,
                detail=detail,
            )
        ]
    )


def _put_back(
    session: Session, model: type[Any], entry: dict[str, Any]
) -> RestoredRows:
    """Give a changed row its old values, unless it was changed again since."""
    row = _load(session, model, entry["key"])
    if row is None and entry["old_key"] != entry["key"]:
        row = _load(session, model, entry["old_key"])
    if row is None:
        return _left(entry, LeftReason.MISSING)
    content = _content(row)
    new_values = entry["new_values"]
    if all(_same(content[name], entry["old_row"][name]) for name in new_values):
        return RestoredRows(already_put_back=1)
    if not all(_same(content[name], value) for name, value in new_values.items()):
        return _left(entry, LeftReason.CHANGED_SINCE)
    _set_values(
        row,
        {name: _from_json(model, name, entry["old_row"][name]) for name in new_values},
    )
    session.flush()
    return RestoredRows(put_back=1)


def _other_references(
    session: Session, database: RewriteDatabase, entry: dict[str, Any]
) -> dict[str, int]:
    """Count the rows, by table, that refer to an added row and aren't parts of it."""
    models = database.models()
    model = models[entry["table"]]
    key_values = {
        f"{model.__tablename__}.{name}": _from_json(model, name, value)
        for name, value in entry["key"].items()
    }
    part_ids: dict[str, list[Any]] = {}
    for part in entry["parts"]:
        part_model = models[part["table"]]
        (key_name,) = _key_names(part_model)
        part_ids.setdefault(part["table"], []).append(
            _from_json(part_model, key_name, part["key"][key_name])
        )
    counts: dict[str, int] = {}
    for table, referring_model in models.items():
        for name, column in _columns(referring_model).items():
            for foreign_key in column.foreign_keys:
                if foreign_key.target_fullname not in key_values:
                    continue
                statement = (
                    select(func.count())
                    .select_from(referring_model)
                    .where(
                        getattr(referring_model, name)
                        == key_values[foreign_key.target_fullname]
                    )
                )
                if table in part_ids:
                    (key_name,) = _key_names(referring_model)
                    statement = statement.where(
                        getattr(referring_model, key_name).not_in(part_ids[table])
                    )
                count = session.scalar(statement) or 0
                if count:
                    counts[table] = counts.get(table, 0) + count
    return counts


def _delete_added(
    session: Session, database: RewriteDatabase, entry: dict[str, Any]
) -> RestoredRows:
    """Delete an added row and its parts, unless something else refers to it."""
    models = database.models()
    if _load(session, models[entry["table"]], entry["key"]) is None:
        return RestoredRows(already_deleted=1)
    references = _other_references(session, database, entry)
    if references:
        return _left(entry, LeftReason.REFERRED_TO, references)
    for deleted in (*entry["parts"], entry):
        model = models[deleted["table"]]
        session.execute(
            delete(model).where(
                *(
                    getattr(model, name) == _from_json(model, name, value)
                    for name, value in deleted["key"].items()
                )
            )
        )
    return RestoredRows(deleted=1)


def _undo(
    session: Session, database: RewriteDatabase, entry: dict[str, Any]
) -> RestoredRows:
    if entry["change"] == "changed":
        return _put_back(session, database.models()[entry["table"]], entry)
    if not database.declares_foreign_keys:
        return _left(entry, LeftReason.REFERENCES_UNKNOWN)
    try:
        # A refused statement ends PostgreSQL's transaction, but not the one
        # around this savepoint.
        with session.begin_nested():
            return _delete_added(session, database, entry)
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) != INSUFFICIENT_PRIVILEGE:
            raise
        return _left(entry, LeftReason.ROLE_MAY_NOT_DELETE)


def restore(
    path: Path,
    databases: Sequence[RewriteDatabase],
    *,
    command: str,
    environment: Mapping[str, str],
) -> RestoredRows:
    """Undo the changes in ``command``'s backup file, the last one first.

    Raise BackupFileError when the file isn't one of that command's, or is
    from another environment.
    """
    databases_by_name = {database.name: database for database in databases}
    entries = _read_backup(path, command=command, environment=environment)
    entries.reverse()
    restored = RestoredRows()

    def undo_batch(database: RewriteDatabase, batch: Sequence[dict[str, Any]]) -> None:
        undone = RestoredRows()
        with database.sessions.begin() as session:
            for entry in batch:
                undone.add(_undo(session, database, entry))
        restored.add(undone)

    start = 0
    while start < len(entries):
        database_name = entries[start]["database"]
        end = start
        while end < len(entries) and entries[end]["database"] == database_name:
            end += 1
        database = databases_by_name[database_name]
        for failed in rewrite_in_batches(
            entries[start:end],
            partial(undo_batch, database),
        ):
            restored.add(
                _left(failed.item, LeftReason.FAILED, type(failed.error).__name__)
            )
        start = end
    return restored
