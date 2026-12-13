"""Validation of the user-report household links against rows already read."""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.services.v2.associations.validators import (
    AssociationConflictError,
    AssociationLinkNotFoundError,
    AssociationNotFoundError,
)
from policyengine_api.services.v2.households.validators import HouseholdNotFoundError
from policyengine_api.services.v2.stored_reports.types import HouseholdReportRead
from policyengine_api.services.v2.user_report_households.transformations import (
    household_input_years,
)
from policyengine_api.services.v2.user_report_households.types import (
    CreatedHouseholdReport,
)
from policyengine_api.services.v2.user_reports.validators import (
    UserReportNotFoundError,
)

if TYPE_CHECKING:
    from uuid import UUID

    from policyengine_api.data.v2.models import (
        Household,
        UserHouseholdAssociation,
        UserReportAssociation,
        UserReportUserHousehold,
    )
    from policyengine_api.services.v2.stored_reports.types import StoredReportRead
    from policyengine_api.services.v2.user_report_households.types import (
        HouseholdContent,
        LinkedAssociations,
        LinkedReport,
        ReportSide,
    )

# The report types a household can be linked to: the society-wide reports.
SOCIETY_WIDE_REPORT_TYPES = frozenset({"economy", "budget_window"})
LINKABLE_REPORTS = "an economy report or a budget window"


class UserReportHouseholdNotFoundError(AssociationNotFoundError):
    """The principal's user-report association has no link with this ID."""


class UserReportHouseholdConflictError(AssociationConflictError):
    """The link can't be stored or changed as the request asks; the message says why."""


class HouseholdReportMismatchError(RuntimeError):
    """A link's report is not a household report with a run, as API v1 creates it."""


def require_link_owner(user_report: UserReportAssociation) -> UUID:
    """Return the user who owns a user-report association that links may name.

    A link's ``user_id`` is required, and its key names the user-report
    association together with that user, so only a user's association has
    links. A team report has no user: raise UserReportNotFoundError for one,
    as for an association the principal doesn't own. The link routes and a
    user's PATCH find only the principal's own associations, by the
    principal's user ID, so they never pass one.
    """
    if user_report.user_id is None:
        msg = f"user-report association {user_report.id} was not found"
        raise UserReportNotFoundError(msg)
    return user_report.user_id


def require_same_link_owner(
    owner_id: UUID, *, requested_owner_id: UUID, user_report_id: UUID
) -> None:
    """Refuse a link whose principal now resolves to another user.

    ``requested_owner_id`` is the user whose user-report association the
    link was asked for, and ``owner_id`` the user the principal resolves to
    when the link is stored. They differ when a signed-in account was
    deleted meanwhile and its principal given a new user. That user owns no
    such association, so raise UserReportNotFoundError (404), as both
    PATCHes do when the user they resolve again owns no association with
    the ID.

    The other changes to a principal's user never reach this check or pass
    it. A browser converted in place into a signed-in user is refused with
    401 while the principal is resolved, before this check. A browser
    merged into an account that already had a user, or one that deleted
    its own account, resolves to the same ID, because resolving inserts a
    browser's missing user again under its ID, so it passes; the link POST
    answers it with 404 when it then finds neither association.
    """
    if owner_id != requested_owner_id:
        msg = f"user-report association {user_report_id} was not found"
        raise UserReportNotFoundError(msg)


def require_user_household_to_link(
    association: UserHouseholdAssociation | None, *, user_household_id: UUID
) -> UserHouseholdAssociation:
    """Return the principal's user-household association, or raise.

    Raise AssociationLinkNotFoundError when the principal has none with this
    ID in the country, as a missing linked record is answered elsewhere.
    """
    if association is None:
        msg = f"User-household association {user_household_id} was not found"
        raise AssociationLinkNotFoundError(msg)
    return association


def require_society_wide_report(
    report: LinkedReport | None, *, user_report_id: UUID
) -> LinkedReport:
    """Return the society-wide report the user-report association names, or raise.

    ``report`` is None when the association names only an API v1 report.
    Raise UserReportHouseholdConflictError for that, for a report of another
    type, and for a report without a baseline simulation, whose policy and
    dynamic the household report takes.
    """
    if report is None:
        msg = (
            f"User-report association {user_report_id} names only an API v1 "
            f"report; households can be linked only to {LINKABLE_REPORTS}"
        )
        raise UserReportHouseholdConflictError(msg)
    if report.report_type not in SOCIETY_WIDE_REPORT_TYPES:
        msg = (
            f"User-report association {user_report_id} names a "
            f"{report.report_type} report; households can be linked only to "
            f"{LINKABLE_REPORTS}"
        )
        raise UserReportHouseholdConflictError(msg)
    report_baseline(report)
    return report


def report_baseline(report: LinkedReport) -> ReportSide:
    """Return the report's baseline side, or raise UserReportHouseholdConflictError."""
    if report.baseline is None:
        msg = (
            f"Report {report.id} has no baseline simulation, so a household "
            "report can't take its policy and dynamic"
        )
        raise UserReportHouseholdConflictError(msg)
    return report.baseline


def require_v2_household(association: UserHouseholdAssociation) -> UUID:
    """Return the API v2 household the user-household association names, or raise.

    Raise UserReportHouseholdConflictError when it names only an API v1
    household, which API v2 can't calculate.
    """
    if association.household_id is None:
        msg = (
            f"User-household association {association.id} names only an API v1 "
            "household; only an API v2 household can be linked to a report"
        )
        raise UserReportHouseholdConflictError(msg)
    return association.household_id


def require_household(household: Household | None, *, household_id: UUID) -> Household:
    """Return the stored household, or raise HouseholdNotFoundError."""
    if household is None:
        msg = f"Household {household_id} was not found"
        raise HouseholdNotFoundError(msg)
    return household


def link_year(report: LinkedReport, *, requested_year: int | None) -> int:
    """Return the year the link calculates the household in, or raise.

    An economy report's link is for the report's year, which a request may
    repeat; a budget window's is for the year the request gives, one of the
    window's. Raise UserReportHouseholdConflictError otherwise.
    """
    if report.year is None:
        msg = f"Report {report.id} has no year to link a household for"
        raise UserReportHouseholdConflictError(msg)
    if report.budget_window_size is None:
        if requested_year is not None and requested_year != report.year:
            msg = (
                f"Report {report.id} is an economy report of {report.year}, so "
                f"its households are linked for {report.year}, not {requested_year}"
            )
            raise UserReportHouseholdConflictError(msg)
        return report.year
    last_year = report.year + report.budget_window_size - 1
    if requested_year is None or not report.year <= requested_year <= last_year:
        given = "no year" if requested_year is None else str(requested_year)
        msg = (
            f"Report {report.id} is a budget window of {report.year} to "
            f"{last_year}, so a household is linked for one of those years, "
            f"not {given}"
        )
        raise UserReportHouseholdConflictError(msg)
    return requested_year


def require_copy_agreed(
    household: HouseholdContent,
    *,
    household_copy: HouseholdContent | None,
    household_id: UUID,
    year: int,
    copy_into_year: bool,
) -> None:
    """Refuse a household of another year unless the request agreed to a copy.

    ``household_copy`` is the household's copy into the link's year, None
    when it needs none (its default year and every input year are the
    link's year). Raise UserReportHouseholdConflictError, naming the
    household's year and the link's, when there is a copy and
    ``copy_into_year`` is false. It takes the copy already made, so a
    household that can't be copied has been refused with that reason
    (HouseholdCopyRefusedError) before a request is asked to agree to a
    copy.
    """
    if household_copy is None or copy_into_year:
        return
    input_years = sorted(household_input_years(household.household_data))
    default_year = (
        "no default year"
        if household.default_year is None
        else f"default year {household.default_year}"
    )
    inputs = f" and inputs for {', '.join(input_years)}" if input_years else ""
    msg = (
        f"Household {household_id} has {default_year}{inputs}, but the link is "
        f"for {year}. Send copy_into_year: true to link a copy of the household "
        f"moved into {year}."
    )
    raise UserReportHouseholdConflictError(msg)


def created_household_report(report: StoredReportRead) -> CreatedHouseholdReport:
    """Return the household report and run created for a link.

    Raise HouseholdReportMismatchError when the simulation service's answer
    was read back as anything else.
    """
    if not isinstance(report, HouseholdReportRead) or report.run is None:
        msg = f"Report {report.id} was not created as a household report with a run"
        raise HouseholdReportMismatchError(msg)
    return CreatedHouseholdReport(
        report_id=report.id, run_id=report.run.id, household_id=report.household_id
    )


def require_associations_unchanged(
    requested: LinkedAssociations,
    *,
    user_report: UserReportAssociation,
    user_household: UserHouseholdAssociation,
) -> None:
    """Refuse a link whose associations name other records than when it was asked.

    The household report was created for the report and household both
    associations named then. Raise UserReportHouseholdConflictError when
    either now names another, so nothing is linked.
    """
    if user_report.report_id != requested.report_id:
        msg = (
            f"User-report association {user_report.id} was changed to name "
            "another report while the household report was created; nothing "
            "was linked"
        )
        raise UserReportHouseholdConflictError(msg)
    if user_household.household_id != requested.household_id:
        msg = (
            f"User-household association {user_household.id} was changed to "
            "name another household while the household report was created; "
            "nothing was linked"
        )
        raise UserReportHouseholdConflictError(msg)


def require_link(
    row: UserReportUserHousehold | None, *, user_report_id: UUID, link_id: UUID
) -> UserReportUserHousehold:
    """Return the link, or raise UserReportHouseholdNotFoundError."""
    if row is None:
        msg = (
            f"User-report association {user_report_id} has no household link {link_id}"
        )
        raise UserReportHouseholdNotFoundError(msg)
    return row


def require_stored_link(
    row: UserReportUserHousehold | None,
    *,
    user_report_id: UUID,
    user_household_id: UUID,
) -> UserReportUserHousehold:
    """Return the link just stored, or the identical one stored first.

    Raise UserReportHouseholdConflictError when neither is there: the link
    an identical request stored was deleted before this one could read it.
    """
    if row is None:
        msg = (
            f"The link of user-household association {user_household_id} to "
            f"user-report association {user_report_id} was deleted while this "
            "request stored it; send the request again"
        )
        raise UserReportHouseholdConflictError(msg)
    return row


def link_household_id(household_id: UUID | None, *, report_id: UUID) -> UUID:
    """Return the household a link's household report calculates.

    Raise HouseholdReportMismatchError when the report calculates none, so
    is not a household report.
    """
    if household_id is None:
        msg = f"Report {report_id}, which a link names, is not a household report"
        raise HouseholdReportMismatchError(msg)
    return household_id


def require_run_of_link_report(
    *, run_exists: bool, run_id: UUID, report_id: UUID
) -> None:
    """Refuse a current run that isn't one of the link's household report's runs."""
    if not run_exists:
        msg = (
            f"Run {run_id} is not a run of household report {report_id}, which "
            "the link names"
        )
        raise UserReportHouseholdConflictError(msg)
