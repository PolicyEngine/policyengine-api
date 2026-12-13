"""The disposable Postgres target and Alembic config of the v2 lifecycle tests."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from alembic.config import Config
from sqlalchemy.dialects import postgresql

from policyengine_api.constants import REPO
from tests.fixtures.database_sessions import schema_inspector

if TYPE_CHECKING:
    from sqlalchemy.engine.interfaces import ReflectedColumn
    from sqlalchemy.orm import Session, sessionmaker


def alembic_v2_config() -> Config:
    return Config(str(REPO / "alembic-v2.ini"))


def table_columns(
    source: Session | sessionmaker[Any], table_name: str
) -> dict[str, ReflectedColumn]:
    """Return a public table's columns by name, as the database describes them.

    ``source`` is a Session, read inside its transaction, or a Session factory
    (see ``schema_inspector``).
    """
    return {
        column["name"]: column
        for column in schema_inspector(source).get_columns(table_name, schema="public")
    }


def schema_shape(sessions: sessionmaker[Any]) -> dict[str, dict[str, Any]]:
    """Reflect each public table's columns, keys, unique constraints, indexes, checks.

    A revision test compares the shapes before and after a revision, so it
    can check that the revision changed only what it says.
    """
    with sessions() as session:
        inspector = schema_inspector(session)
        return {
            table_name: {
                "columns": {
                    column["name"]: (
                        column["type"].compile(dialect=postgresql.dialect()),
                        column["nullable"],
                        column.get("default"),
                    )
                    for column in inspector.get_columns(table_name)
                },
                "foreign_keys": {
                    key["name"]: (
                        tuple(key["constrained_columns"]),
                        key["referred_table"],
                        tuple(key["referred_columns"]),
                        key["options"].get("ondelete"),
                        key["options"].get("onupdate"),
                    )
                    for key in inspector.get_foreign_keys(table_name)
                },
                "unique_constraints": {
                    unique["name"]: tuple(unique["column_names"])
                    for unique in inspector.get_unique_constraints(table_name)
                },
                "indexes": {
                    index["name"]: (
                        tuple(index["column_names"]),
                        index["unique"],
                        index.get("dialect_options", {}).get("postgresql_where"),
                    )
                    for index in inspector.get_indexes(table_name)
                    # A unique constraint's own index is listed with the constraints.
                    if "duplicates_constraint" not in index
                },
                "checks": {
                    check["name"]: check["sqltext"]
                    for check in inspector.get_check_constraints(table_name)
                },
            }
            for table_name in inspector.get_table_names(schema="public")
            if table_name != "alembic_version"
        }
