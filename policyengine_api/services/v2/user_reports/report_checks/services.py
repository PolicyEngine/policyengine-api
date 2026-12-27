"""Checks of what a write leaves a user-report association naming.

A user-report association names a detailed-save report or a v1 report
output, never both after an update that names one, except one the move of v1
report outputs left holding both that keeps its report. An update naming a
detailed-save report takes the place of a API v1 report output. A detailed-save
report's budget window must agree with the association's
``budget_window_years``, and
the association's current run, the run of that report its page shows, must
be one of the report's runs: a budget window's budget-window run, else a
report run. The report itself is read by the caller, in the write's
transaction.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.services.v2.associations.validators import (
    require_one_reference,
)
from policyengine_api.services.v2.user_reports.database_connectors.reads import (
    read_run_of_report_exists,
)
from policyengine_api.services.v2.user_reports.transformations import (
    current_run_columns,
)
from policyengine_api.services.v2.user_reports.validators import (
    require_matching_budget_window,
    require_report_for_current_run,
    require_run_of_report,
)

if TYPE_CHECKING:
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.data.v2.models import UserReportAssociation
    from policyengine_api.services.v2.user_reports.types import (
        NamedReport,
        UserReportUpdateInput,
    )


def validate_saved_budget_window(
    report: NamedReport | None, *, budget_window_years: int | None
) -> None:
    """Check the saved window against the named report's.

    A None ``report`` passes: a v1 report output stores no window of its own.
    Otherwise raise AssociationBudgetWindowConflictError unless
    ``budget_window_years`` agrees with the report's budget window.
    """
    if report is None:
        return
    require_matching_budget_window(
        report_id=report.id,
        budget_window_size=report.budget_window_size,
        budget_window_years=budget_window_years,
    )


def validate_saved_budget_window_after_update(
    report: NamedReport | None,
    *,
    association: UserReportAssociation,
    association_input: UserReportUpdateInput,
) -> None:
    """Check the window the update leaves against the report it leaves named.

    ``report`` is that report (``report_after_update``). Only an update that
    names a report or a window is checked, so a record saved before the check
    can still be renamed.
    """
    supplied = association_input.model_fields_set
    if not supplied.intersection({"report_id", "budget_window_years"}):
        return
    validate_saved_budget_window(
        report,
        budget_window_years=(
            association_input.budget_window_years
            if "budget_window_years" in supplied
            else association.budget_window_years
        ),
    )


def validate_current_run(
    session: Session,
    *,
    report: NamedReport | None,
    current_run_id: UUID | None,
) -> dict[str, UUID | None]:
    """Check, in the write's transaction, that a current run is one of the report's.

    ``report`` is the detailed-save report the saved report names, already
    read (``read_stored_report``). Return both current-run columns, the run
    in the one for the report's type: a budget window's run is a
    budget-window run, any other report's a report run. A None
    ``current_run_id`` clears both. Raise AssociationCurrentRunConflictError
    for a run without a report or one that isn't a run of that report.
    """
    require_report_for_current_run(
        report_id=None if report is None else report.id,
        current_run_id=current_run_id,
    )
    if report is None or current_run_id is None:
        return current_run_columns(None, budget_window=False)
    budget_window = report.type == "budget_window"
    require_run_of_report(
        run_of_report=read_run_of_report_exists(
            session,
            report_id=report.id,
            run_id=current_run_id,
            budget_window=budget_window,
        ),
        run_id=current_run_id,
        report_id=report.id,
        budget_window=budget_window,
    )
    return current_run_columns(current_run_id, budget_window=budget_window)


def current_run_after_update(
    session: Session,
    *,
    association: UserReportAssociation,
    association_input: UserReportUpdateInput,
    report: NamedReport | None,
) -> dict[str, UUID | None]:
    """Return the current-run columns an update sets; empty keeps them.

    ``report`` is the report the update leaves named (``report_after_update``),
    read whenever the update supplies ``report_id`` or ``current_run_id``. A
    supplied ``current_run_id`` is checked against it
    (``validate_current_run``); naming another report without one clears the
    current run, which was a run of the report named before.
    """
    supplied = association_input.model_fields_set
    if "current_run_id" in supplied:
        return validate_current_run(
            session, report=report, current_run_id=association_input.current_run_id
        )
    if "report_id" in supplied and association_input.report_id != association.report_id:
        return current_run_columns(None, budget_window=False)
    return {}


def names_report_for_association_with_v1_number(
    association: UserReportAssociation, association_input: UserReportUpdateInput
) -> bool:
    """Return whether the update names a report for an association with a API v1 number.

    That association names only a API v1 report output, or holds both references,
    as only the move of API v1 report outputs writes one: its API v1 report output,
    and the detailed-save report made of that output. An update naming a
    detailed-save report and no API v1 report output keeps only the report it
    names (``moved_references_after_update``).
    """
    supplied = association_input.model_fields_set
    return (
        association.legacy_report_id is not None
        and "report_id" in supplied
        and "legacy_report_id" not in supplied
    )


def moved_references_after_update(
    association: UserReportAssociation, association_input: UserReportUpdateInput
) -> dict[str, None]:
    """Return the v1 report number an update clears; empty keeps it.

    An update naming a detailed-save report for an association that names
    only a API v1 report output, or another one for an association the move left
    holding both, clears its ``legacy_report_id``, which no longer describes
    the report, so the association keeps its ID, and its link, with the new
    report. One naming the report the move gave it keeps both.
    """
    if (
        names_report_for_association_with_v1_number(association, association_input)
        and association_input.report_id != association.report_id
    ):
        return {"legacy_report_id": None}
    return {}


def require_one_report_after_update(
    association: UserReportAssociation, association_input: UserReportUpdateInput
) -> None:
    """Raise AssociationReferenceConflictError if the update leaves both references.

    Only an update that names a reference is checked, so a record the
    production migration saved with both can still be renamed. An update
    naming a detailed-save report, and no API v1 report output, for a record
    with a API v1 report number passes: it keeps only the report it names
    (``moved_references_after_update``). One naming a API v1 report output for a
    record that names a detailed-save report is refused, since that report
    stays, and so is one naming both.
    """
    supplied = association_input.model_fields_set
    if not supplied.intersection(
        {"report_id", "legacy_report_id"}
    ) or names_report_for_association_with_v1_number(association, association_input):
        return
    require_one_reference(
        "report",
        detailed_save_id=(
            association_input.report_id
            if "report_id" in supplied
            else association.report_id
        ),
        legacy_id=(
            association_input.legacy_report_id
            if "legacy_report_id" in supplied
            else association.legacy_report_id
        ),
    )
