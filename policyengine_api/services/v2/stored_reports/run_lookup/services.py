"""Find the report, and the run of it, that a read answers.

Every read of a report finds its run here: the report service's own reads,
and the survey households' (``survey_households.services``).
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from policyengine_api.services.v2.stored_reports.database_connectors.reads import (
    read_budget_window_years,
    read_report_rows,
)
from policyengine_api.services.v2.stored_reports.database_connectors.reads_runs import (
    read_budget_window_run,
    read_report_run,
)
from policyengine_api.services.v2.stored_reports.requester_views.services import (
    requesters_view,
)
from policyengine_api.services.v2.stored_reports.validators import (
    require_budget_window_year,
    require_report,
    require_report_run,
    require_window_year_run,
)

if TYPE_CHECKING:
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.services.v2.identity.types import AccountPrincipal
    from policyengine_api.services.v2.stored_reports.types import StoredReportRows


def stored_report(
    session: Session, *, country_id: str, report_id: UUID
) -> StoredReportRows:
    """Return the country's report with its default run (see ``read_report_rows``).

    Raise StoredReportNotFoundError when the country has no such report.
    """
    rows = read_report_rows(session, country_id=country_id, report_ids=(report_id,))
    return require_report(
        next(iter(rows), None), report_id=report_id, country_id=country_id
    )


def _with_run(
    session: Session, stored: StoredReportRows, run_id: UUID
) -> StoredReportRows:
    """Return the report's rows with its run ``run_id`` in place of the one read.

    A budget window's run is a budget-window run, read with its years; any
    other report's is one of its own report runs. Raise ReportRunNotFoundError
    when the report has no such run.
    """
    report_id = stored.report.id
    if stored.report.type == "budget_window":
        window_run = require_report_run(
            read_budget_window_run(session, report_id=report_id, run_id=run_id),
            report_id=report_id,
            run_id=run_id,
        )
        years = read_budget_window_years(session, [window_run.id])
        return replace(
            stored,
            budget_window_run=window_run,
            budget_window_years=years.get(window_run.id, ()),
        )
    run = require_report_run(
        read_report_run(session, report_id=report_id, run_id=run_id),
        report_id=report_id,
        run_id=run_id,
    )
    return replace(stored, run=run)


def as_seen_with_run(
    session: Session,
    stored: StoredReportRows,
    *,
    run_id: UUID | None,
    requester: AccountPrincipal | None,
    recorded_user_id: UUID | None = None,
) -> StoredReportRows:
    """Return the report as the requester sees it, with the run a read answers.

    That run is ``run_id`` (see ``_with_run``); without it, the requester's
    newest recorded run, else the report's default run.
    """
    (stored,) = requesters_view(
        session,
        [stored],
        requester=requester,
        recorded_user_id=recorded_user_id,
        with_requested_runs=run_id is None,
    )
    if run_id is None:
        return stored
    return _with_run(session, stored, run_id)


def as_seen_with_window_year_run(
    session: Session,
    stored: StoredReportRows,
    *,
    year: int,
    run_id: UUID | None,
    requester: AccountPrincipal | None,
) -> StoredReportRows:
    """Return the budget window as the requester sees it, with its run for ``year``.

    The window run is ``run_id``, else the one ``as_seen_with_run`` reads
    without it; that run's report run for ``year`` is the run, or None for a
    window with no run. Raise NotABudgetWindowError when the report is not a
    budget window, BudgetWindowYearNotFoundError when ``year`` is outside its
    window, and BudgetWindowResultUnreadableError when the window run has no
    report run for ``year``.
    """
    require_budget_window_year(stored.report, year=year)
    stored = as_seen_with_run(session, stored, run_id=run_id, requester=requester)
    return replace(
        stored,
        run=require_window_year_run(
            stored.budget_window_run, stored.budget_window_years, year=year
        ),
    )
