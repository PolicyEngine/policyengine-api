"""Database-independent validation for v2 user-report operations."""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.services.v2.associations.validators import (
    AssociationConflictError,
    AssociationLinkNotFoundError,
    AssociationNotFoundError,
    AssociationReferenceConflictError,
)

if TYPE_CHECKING:
    from uuid import UUID

    from policyengine_api.data.v2.models import UserReportAssociation
    from policyengine_api.services.v2.user_reports.types import (
        NamedReport,
        UserReportUpdateInput,
    )


class UserReportNotFoundError(AssociationNotFoundError):
    """Raised when an association is absent for the caller and country."""


class AssociationReportNotFoundError(LookupError):
    """A saved report names a detailed-save report the country does not have."""


class AssociationBudgetWindowConflictError(AssociationReferenceConflictError):
    """A saved report's budget_window_years disagrees with the report it names."""


class AssociationCurrentRunConflictError(AssociationReferenceConflictError):
    """A saved report's current_run_id is not a run of the report it names (400)."""


class TeamReportReferenceError(AssociationReferenceConflictError):
    """A team report would name what only a user's association may."""


# A team report has no user, so no user-policy association is its own.
TEAM_REPORT_POLICY_LINK_MESSAGE = "A team report can't link to user-policy associations"
# The move of v1 report outputs reads each association's user.
TEAM_REPORT_V1_REPORT_MESSAGE = (
    "A team report names an API v2 report, not an API v1 report number"
)


class CopySourceNotFoundError(AssociationLinkNotFoundError):
    """A copy names a source association the country doesn't have (422)."""


class CopySourceReportConflictError(AssociationReferenceConflictError):
    """A copy names another report than the association it is copied from (400)."""


COPY_SOURCE_REPORT_MESSAGE = (
    "A copy names the same report as the user-report association it is copied from"
)


def require_copy_source(
    source: UserReportAssociation | None, *, source_id: UUID, country_id: str
) -> UserReportAssociation:
    """Return the association a copy is made from, or raise CopySourceNotFoundError."""
    if source is None:
        msg = (
            f"User-report association {source_id} was not found in country "
            f"{country_id!r}"
        )
        raise CopySourceNotFoundError(msg)
    return source


def require_copy_names_source_report(
    source: UserReportAssociation,
    *,
    report_id: UUID | None,
    legacy_report_id: int | None,
) -> None:
    """Raise CopySourceReportConflictError unless the copy names its source's report.

    The copy names the same detailed-save report, or the same v1 report
    output, as its source. A source the move of v1 report outputs has
    repointed names both, so a copy naming either matches it.
    """
    names_source_report = (report_id is not None and report_id == source.report_id) or (
        legacy_report_id is not None and legacy_report_id == source.legacy_report_id
    )
    if not names_source_report:
        raise CopySourceReportConflictError(COPY_SOURCE_REPORT_MESSAGE)


class PublishedUserReportRepointError(AssociationConflictError):
    """A published saved report can't name another report until withdrawn (409)."""


class PublishedUserReportNameRequiredError(AssociationConflictError):
    """A published saved report's name is its page's title, so it stays set (409)."""


# A saved report stores a window of one year as no window.
SMALLEST_SAVED_BUDGET_WINDOW = 2

# The foreign key from saved reports to reports (``RESTRICT``).
SAVED_REPORT_FOREIGN_KEY = "fk_user_report_associations_report_id_reports"


def report_not_found(
    *, report_id: UUID, country_id: str
) -> AssociationReportNotFoundError:
    """Return the error for a detailed-save report the country does not have."""
    return AssociationReportNotFoundError(
        f"Report {report_id} was not found in country {country_id!r}"
    )


def require_stored_report(
    report: NamedReport | None, *, report_id: UUID, country_id: str
) -> NamedReport:
    """Return the report, or raise AssociationReportNotFoundError if it is None."""
    if report is None:
        raise report_not_found(report_id=report_id, country_id=country_id)
    return report


def require_matching_budget_window(
    *,
    report_id: UUID,
    budget_window_size: int | None,
    budget_window_years: int | None,
) -> None:
    """Raise unless the saved report's window agrees with the report's own.

    ``budget_window_size`` is the report's window, and ``budget_window_years``
    the saved report's. A report with a window of two or more years needs the
    same number; any other report, whose window is one year or none, needs
    none, since a saved report stores a one-year window as none. Raise
    AssociationBudgetWindowConflictError when they disagree.
    """
    if (
        budget_window_size is not None
        and budget_window_size >= SMALLEST_SAVED_BUDGET_WINDOW
    ):
        if budget_window_years != budget_window_size:
            msg = (
                f"budget_window_years must be {budget_window_size}, the budget "
                f"window of report {report_id}"
            )
            raise AssociationBudgetWindowConflictError(msg)
        return
    if budget_window_years is not None:
        msg = (
            f"budget_window_years must be null: report {report_id} has no budget "
            "window of two or more years"
        )
        raise AssociationBudgetWindowConflictError(msg)


def require_report_for_current_run(
    *, report_id: UUID | None, current_run_id: UUID | None
) -> None:
    """Refuse a current run on a saved report that names no detailed-save report.

    Only a detailed-save report has runs, so a saved report naming only a v1
    report output has none. Raise AssociationCurrentRunConflictError.
    """
    if current_run_id is not None and report_id is None:
        msg = (
            f"current_run_id {current_run_id} needs a report_id: a saved report "
            "naming only a v1 report output has no runs"
        )
        raise AssociationCurrentRunConflictError(msg)


def require_run_of_report(
    *, run_of_report: bool, run_id: UUID, report_id: UUID, budget_window: bool
) -> None:
    """Raise AssociationCurrentRunConflictError unless ``run_of_report``.

    ``run_of_report`` says whether ``run_id`` is a run of the report: a
    budget-window run of a budget window (``budget_window``), else a report
    run of the report.
    """
    if run_of_report:
        return
    kind = "budget-window run" if budget_window else "report run"
    msg = f"current_run_id {run_id} is not a {kind} of report {report_id}"
    raise AssociationCurrentRunConflictError(msg)


def require_user_report(
    association: UserReportAssociation | None,
    *,
    association_id: UUID,
) -> UserReportAssociation:
    """Return the association, or raise UserReportNotFoundError if it is None."""
    if association is None:
        msg = f"user-report association {association_id} was not found"
        raise UserReportNotFoundError(msg)
    return association


def require_owned_user_policy(*, owned: bool, user_policy_id: UUID) -> None:
    """Raise AssociationLinkNotFoundError unless a linked saved policy is ``owned``.

    ``owned`` says whether the report's owner has that saved policy in the
    report's country.
    """
    if not owned:
        msg = (
            f"user-policy association {user_policy_id} was not found for this "
            "user and country"
        )
        raise AssociationLinkNotFoundError(msg)


def is_blank_name(name: str | None) -> bool:
    """Return whether a saved report's name is missing or only blanks.

    A published report's title is its saved report's name, so such a name
    can't be published or left on a published saved report.
    """
    return not (name or "").strip()


def require_published_report_kept(
    *,
    association: UserReportAssociation,
    association_input: UserReportUpdateInput,
    published: bool,
) -> None:
    """Refuse an update that would change what a published saved report's page shows.

    Raise PublishedUserReportRepointError when ``published`` and the update
    names another report, and PublishedUserReportNameRequiredError when it
    clears the name, the page's title, or leaves it only blanks.
    """
    if not published:
        return
    supplied = association_input.model_fields_set
    if "report_id" in supplied and association_input.report_id != association.report_id:
        msg = (
            f"Saved report {association.id} is published, so it can't name "
            "another report; withdraw its published page first"
        )
        raise PublishedUserReportRepointError(msg)
    if "name" in supplied and is_blank_name(association_input.name):
        msg = (
            f"Saved report {association.id} is published, and its name is the "
            "page's title; give it another name, or withdraw the page first"
        )
        raise PublishedUserReportNameRequiredError(msg)
