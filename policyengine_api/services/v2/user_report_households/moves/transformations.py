"""Deterministic conversions for household links that move."""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.services.v2.user_report_households.moves.types import (
    LinkState,
)

if TYPE_CHECKING:
    from policyengine_api.data.v2.models import UserReportUserHousehold


def link_state(row: UserReportUserHousehold) -> LinkState:
    """Return the values of a link row that a move checks again before it writes."""
    return LinkState(
        id=row.id,
        user_report_id=row.user_report_id,
        user_household_id=row.user_household_id,
        year=row.year,
        report_id=row.report_id,
        current_run_id=row.current_report_run_id,
    )
