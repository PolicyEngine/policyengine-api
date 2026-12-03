"""``user_report_associations.provisions``, the copy of a saved report's reform.

Saved reports used to keep a copy of their reform's changes in this column.
Pages read the report's policy and dynamic records instead, so
``UserReportAssociation`` no longer maps the column, and D1 · 10's revision
drops it. Until then the rows saved before keep their copies, and tests store
and read the column through this class, on a registry of its own. No code
creates a table from it: the v2 schema creates the table.
"""

# No ``from __future__ import annotations``: SQLAlchemy reads the class's
# ``Mapped`` annotations when it maps it, so their names stay imported at
# runtime.
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped, Session, mapped_column, registry

saved_report_reform_copies = registry()


@saved_report_reform_copies.mapped
class SavedReportReformCopy:
    """A saved report's ID and the copy of its reform's changes it holds, if any."""

    __tablename__ = "user_report_associations"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    provisions: Mapped[Any] = mapped_column(
        sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=True
    )


def stored_reform_copy(session: Session, user_report_id: UUID) -> Any:
    """Return the copy the saved report's row holds, or None."""
    row = session.get(SavedReportReformCopy, user_report_id)
    assert row is not None
    return row.provisions


def store_reform_copy(session: Session, user_report_id: UUID, copy: Any) -> None:
    """Store ``copy`` in the saved report's row, as saves before D1 · 5a did."""
    session.execute(
        sa.update(SavedReportReformCopy)
        .where(SavedReportReformCopy.id == user_report_id)
        .values(provisions=copy)
    )
