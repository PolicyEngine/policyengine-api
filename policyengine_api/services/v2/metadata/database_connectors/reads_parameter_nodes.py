"""Database selections for parameter nodes' labels and descriptions."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlmodel import Session, col, select

from policyengine_api.data.v2.models import ParameterNode
from policyengine_api.services.v2.metadata.database_connectors.reads import read_rows
from policyengine_api.services.v2.metadata.types import ParameterNodeTextRow

if TYPE_CHECKING:
    from collections.abc import Collection
    from uuid import UUID


def read_parameter_node_texts(
    session: Session, *, model_version_id: UUID, node_names: Collection[str]
) -> list[ParameterNodeTextRow]:
    """Return each named node's name, stored label and stored description.

    The nodes are the model version's; names it has no node for are absent.
    Rows are in name order.
    """
    if not node_names:
        return []
    rows = read_rows(
        session,
        select(
            col(ParameterNode.name),
            col(ParameterNode.label),
            col(ParameterNode.description),
        )
        .where(
            col(ParameterNode.tax_benefit_model_version_id) == model_version_id,
            col(ParameterNode.name).in_(sorted(node_names)),
        )
        .order_by(col(ParameterNode.name)),
    )
    return [ParameterNodeTextRow(*row) for row in rows]
