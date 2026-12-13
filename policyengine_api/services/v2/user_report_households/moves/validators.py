"""Checks, against rows already read, of household links that move."""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.services.v2.user_report_households.moves.transformations import (
    link_state,
)
from policyengine_api.services.v2.user_report_households.validators import (
    LINKABLE_REPORTS,
    SOCIETY_WIDE_REPORT_TYPES,
    UserReportHouseholdConflictError,
    report_baseline,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from uuid import UUID

    from policyengine_api.data.v2.models import (
        UserHouseholdAssociation,
        UserReportAssociation,
        UserReportUserHousehold,
    )
    from policyengine_api.services.v2.user_report_households.moves.types import (
        HouseholdLinkMoves,
        LinkState,
    )
    from policyengine_api.services.v2.user_report_households.types import (
        HouseholdCopyStore,
        HouseholdReportCreator,
        LinkedReport,
    )

NOTHING_CHANGED = (
    "while the household reports its links move to were created; nothing was changed"
)


class LinkMoveUnavailableError(RuntimeError):
    """The service was built without a service that moving household links needs."""


def require_link_move_reports(
    reports: HouseholdReportCreator | None,
) -> HouseholdReportCreator:
    """Return the report service, or raise LinkMoveUnavailableError if None."""
    if reports is None:
        msg = "Moving household links needs the report service, which is not configured"
        raise LinkMoveUnavailableError(msg)
    return reports


def require_link_move_households(
    households: HouseholdCopyStore | None,
) -> HouseholdCopyStore:
    """Return the households service, or raise LinkMoveUnavailableError if None."""
    if households is None:
        msg = (
            "Copying a household for a household link needs the households "
            "service, which is not configured"
        )
        raise LinkMoveUnavailableError(msg)
    return households


def _report_years(report: LinkedReport) -> range:
    """Return the years a society-wide report calculates."""
    if report.year is None:
        return range(0)
    return range(report.year, report.year + (report.budget_window_size or 1))


def _report_description(report: LinkedReport) -> str:
    if report.year is None:
        return "a report without a year"
    if report.budget_window_size is None:
        return f"an economy report of {report.year}"
    last_year = report.year + report.budget_window_size - 1
    return f"a budget window of {report.year} to {last_year}"


def require_report_for_links(
    report: LinkedReport | None, *, user_report_id: UUID, link_years: Collection[int]
) -> LinkedReport:
    """Return the report a user-report association with links may name, or raise.

    ``report`` is None when the PATCH leaves the association naming only an
    API v1 report, or none. Raise UserReportHouseholdConflictError for that,
    for a report that isn't an economy report or a budget window, for one
    without a baseline simulation, and for one that doesn't calculate every
    year in ``link_years``, the years of the association's links.
    """
    has_links = f"User-report association {user_report_id} has linked households"
    if report is None:
        msg = (
            f"{has_links}, so it can name only {LINKABLE_REPORTS}, not only an "
            "API v1 report; unlink its households first"
        )
        raise UserReportHouseholdConflictError(msg)
    if report.report_type not in SOCIETY_WIDE_REPORT_TYPES:
        msg = (
            f"{has_links}, so it can name only {LINKABLE_REPORTS}; report "
            f"{report.id} is a {report.report_type} report"
        )
        raise UserReportHouseholdConflictError(msg)
    report_baseline(report)
    missing_years = sorted(set(link_years) - set(_report_years(report)))
    if missing_years:
        msg = (
            f"{has_links} for {', '.join(str(year) for year in missing_years)}, "
            f"which report {report.id}, {_report_description(report)}, doesn't "
            "calculate; unlink them first"
        )
        raise UserReportHouseholdConflictError(msg)
    return report


def require_household_for_links(
    household_id: UUID | None, *, user_household_id: UUID
) -> UUID:
    """Return the API v2 household a linked user-household association may name.

    Raise UserReportHouseholdConflictError when the PATCH leaves it naming
    only an API v1 household, which API v2 can't calculate for its links.
    """
    if household_id is None:
        msg = (
            f"User-household association {user_household_id} is linked to "
            "reports, so it can name only an API v2 household, not only an API "
            "v1 household; unlink it first"
        )
        raise UserReportHouseholdConflictError(msg)
    return household_id


def require_user_reports_found(
    named_reports: Mapping[UUID, UUID | None], *, user_report_ids: Collection[UUID]
) -> None:
    """Refuse a move when a link's user-report association was deleted as it was read.

    ``named_reports`` are the user-report associations found for links
    naming ``user_report_ids``; raise UserReportHouseholdConflictError when
    one is missing.
    """
    missing = sorted(
        str(user_report_id)
        for user_report_id in user_report_ids
        if user_report_id not in named_reports
    )
    if missing:
        msg = (
            "The user-report association of a household link "
            f"({', '.join(missing)}) was deleted while the links were read; "
            "nothing was changed"
        )
        raise UserReportHouseholdConflictError(msg)


def require_user_report_unchanged(
    user_report: UserReportAssociation, *, report_id: UUID | None
) -> None:
    """Refuse a move when the user-report association names another report than it did.

    Raise UserReportHouseholdConflictError unless it names ``report_id``,
    the report it named when its links were read.
    """
    if user_report.report_id != report_id:
        msg = (
            f"User-report association {user_report.id} was changed to name "
            f"another report {NOTHING_CHANGED}"
        )
        raise UserReportHouseholdConflictError(msg)


def require_user_household_unchanged(
    planned: HouseholdLinkMoves,
    *,
    user_household: UserHouseholdAssociation,
    household_id: UUID | None,
) -> None:
    """Refuse a move when the user-household association names another household.

    It must still name the household it named when its links were read,
    and the PATCH, resolved again, must still name ``planned``'s new
    household (``household_id``). Raise UserReportHouseholdConflictError
    otherwise.
    """
    if (
        user_household.household_id != planned.household_id
        or household_id != planned.new_household_id
    ):
        msg = (
            f"User-household association {user_household.id} was changed to "
            f"name another household {NOTHING_CHANGED}"
        )
        raise UserReportHouseholdConflictError(msg)


def require_user_reports_unchanged(
    user_reports: Sequence[UserReportAssociation],
    *,
    named_reports: Mapping[UUID, UUID | None],
) -> None:
    """Refuse a move when a link's user-report association changed.

    ``user_reports`` are the links' user-report associations as the write
    reads them, and ``named_reports`` the report each named when the links
    were read. Raise UserReportHouseholdConflictError when one is gone or
    names another report.
    """
    found = {user_report.id: user_report.report_id for user_report in user_reports}
    changed = sorted(
        str(user_report_id)
        for user_report_id, report_id in named_reports.items()
        if user_report_id not in found or found[user_report_id] != report_id
    )
    if changed:
        msg = (
            "The user-report association of a household link "
            f"({', '.join(changed)}) was changed or deleted {NOTHING_CHANGED}"
        )
        raise UserReportHouseholdConflictError(msg)


def require_links_unchanged(
    rows: Sequence[UserReportUserHousehold],
    expected: Sequence[LinkState],
    *,
    association: str,
) -> None:
    """Refuse a move when the links aren't the ones first read, as they were then.

    ``rows`` are the association's links as the write reads them, and
    ``expected`` as the first read found them. Raise
    UserReportHouseholdConflictError when a link was added, deleted or
    changed in between; ``association`` names the association.
    """
    if {row.id: link_state(row) for row in rows} != {
        state.id: state for state in expected
    }:
        msg = f"The household links of {association} were changed {NOTHING_CHANGED}"
        raise UserReportHouseholdConflictError(msg)
