"""Deterministic conversions for household links that move."""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.services.v2.user_report_households.moves.types import (
    LinkState,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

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


def link_years_under_report(
    links: Sequence[LinkState], *, report_years: range
) -> dict[UUID, int]:
    """Return the year each link ends in under a report, by link ID.

    ``report_years`` are the years the report calculates. A link for one of
    them keeps its year, and any other moves to the first. A user-household
    association has at most one link for each year, so a link that would
    move to a year another of its links ends in is left out: of several
    that would move there, the link for the earliest year stays.
    """
    years = {link.id: link.year for link in links if link.year in report_years}
    taken = {(link.user_household_id, link.year) for link in links if link.id in years}
    first_year = report_years[0]
    moving = (link for link in links if link.id not in years)
    for link in sorted(moving, key=lambda link: link.year):
        ends_in = (link.user_household_id, first_year)
        if ends_in not in taken:
            taken.add(ends_in)
            years[link.id] = first_year
    return years
