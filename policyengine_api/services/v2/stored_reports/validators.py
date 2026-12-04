"""Database-independent checks of v2 reports and their runs."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar

from policyengine_api.data.v2.models import UserType
from policyengine_api.services.v2.identity.validators import user_type_meets_minimum
from policyengine_api.services.v2.stored_reports.budget_window_results.types import (
    BudgetWindowResultUnreadableError,
)
from policyengine_api.services.v2.stored_reports.economy_results.types import (
    EconomyResultUnreadableError,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

    from policyengine_api.data.v2.models import BudgetWindowRun, Report, ReportRun
    from policyengine_api.data.v2.models.reports import ReportType
    from policyengine_api.services.v2.report_run_records.types import (
        CheckedRequester,
    )
    from policyengine_api.services.v2.stored_reports.types import StoredReportRows

# A report run, or a budget window's budget-window run.
RunT = TypeVar("RunT")


class StoredReportNotFoundError(LookupError):
    """No report has this ID in the requested country."""


class ReportRunNotFoundError(LookupError):
    """The report has no run with the ID a read names."""


class BudgetWindowYearNotFoundError(LookupError):
    """A read names a year outside the report's budget window."""


class NotABudgetWindowError(ValueError):
    """A read names a year of a report that isn't a budget window."""


class ReportStorageError(RuntimeError):
    """The detailed-save database could not be read."""


class CreatedReportUnreadableError(RuntimeError):
    """The simulation service created the report, but it could not be read back.

    The simulation service answered with the report's ID, so the report
    exists and submitting it again would create another. ``report_id``,
    ``run_id`` (the run the answer named, which a read names to answer it)
    and ``country_id`` say where to read it; the error's cause says why
    reading it back failed.
    """

    def __init__(self, *, report_id: UUID, run_id: UUID, country_id: str) -> None:
        """Name the created report, its run and its country."""
        super().__init__(
            f"The simulation service created report {report_id} in country "
            f"{country_id!r}, but it could not be read back"
        )
        self.report_id = report_id
        self.run_id = run_id
        self.country_id = country_id


class ForcedRerunRequiresSignInError(PermissionError):
    """A forced re-run sent no user credential; only an admin user may force one."""


class ForcedRerunRequiresAdminError(PermissionError):
    """A forced re-run's user is below admin; only an admin user may force one."""


class CliffsNotAvailableError(ValueError):
    """A re-run asked for cliffs of a report that has none.

    Only an economy report's simulation runs have cliff calculations: a
    household report's and a budget window's have none.
    """


# How a refusal names each type of report.
_REPORT_TYPE_NAMES: dict[ReportType, str] = {
    "economy": "an economy report",
    "household": "a household report",
    "budget_window": "a budget window",
}


class VariablesNotAvailableError(ValueError):
    """A re-run listed variables to calculate for a report that takes no list.

    Only a household report's simulation runs calculate a household, so only
    its re-run may list the variables to calculate: an economy report's and a
    budget window's calculate a region's data.
    """

    def __init__(self, report_type: ReportType) -> None:
        """Name the report's type, ``report_type``, in the message."""
        super().__init__(
            "Only a household report lists the variables to calculate; this "
            f"report is {_REPORT_TYPE_NAMES[report_type]}"
        )
        self.report_type = report_type


def require_variables_available(
    report_type: ReportType, variables: Sequence[str] | None
) -> None:
    """Raise VariablesNotAvailableError when a non-household re-run lists variables."""
    if variables is not None and report_type != "household":
        raise VariablesNotAvailableError(report_type)


def require_budget_window_year(report: Report, *, year: int) -> None:
    """Allow a read of ``year`` of the report only for a year of its budget window.

    The window is ``report.budget_window_size`` years from its first year,
    ``report.year``. Raise NotABudgetWindowError when the report's type is
    economy or household, and BudgetWindowYearNotFoundError when ``year`` is
    outside the window or the window names no first year.
    """
    if report.type != "budget_window":
        described = (
            "an economy report" if report.type == "economy" else "a household report"
        )
        msg = (
            f"Report {report.id} is {described}, not a budget window, so it has "
            f"no year {year}"
        )
        raise NotABudgetWindowError(msg)
    first_year, window_size = report.year, report.budget_window_size
    # The database requires a budget window's size (ck_reports_type), so only
    # its first year can be missing.
    if first_year is None or window_size is None:
        msg = (
            f"Report {report.id}'s budget window names no first year, so it has "
            f"no year {year}"
        )
        raise BudgetWindowYearNotFoundError(msg)
    last_year = first_year + window_size - 1
    if not first_year <= year <= last_year:
        msg = (
            f"Report {report.id}'s budget window covers {first_year} to "
            f"{last_year}, not {year}"
        )
        raise BudgetWindowYearNotFoundError(msg)


def require_window_year_run(
    window_run: BudgetWindowRun | None, year_runs: Sequence[ReportRun], *, year: int
) -> ReportRun | None:
    """Return the window run's report run for ``year``, or None without a window run.

    The simulation service stores every year's report run with its window
    run, so a window run lacking the year is a stored state it never writes:
    raise BudgetWindowResultUnreadableError for it, rather than read the year
    as never run.
    """
    if window_run is None:
        return None
    year_run = next((run for run in year_runs if run.year == year), None)
    if year_run is None:
        msg = f"budget-window run {window_run.id} has no report run for {year}"
        raise BudgetWindowResultUnreadableError(msg)
    return year_run


def require_cliffs_available(report_type: ReportType, *, include_cliffs: bool) -> None:
    """Raise CliffsNotAvailableError when a re-run asks for cliffs it can't have.

    Only an economy report's simulation runs have cliff calculations.
    """
    if include_cliffs and report_type != "economy":
        name = "a household report" if report_type == "household" else "a budget window"
        msg = f"include_cliffs: {name} has no cliff impacts, so it cannot be true"
        raise CliffsNotAvailableError(msg)


FORCED_RERUN_SIGN_IN_MESSAGE = (
    "Only admin users may force a re-run: sign in with a bearer access token"
)
FORCED_RERUN_ADMIN_MESSAGE = "Only admin users may force a re-run"


def require_admin_to_force(requester: CheckedRequester | None) -> None:
    """Allow a forced re-run only for a requester whose stored type is admin.

    Raise ForcedRerunRequiresSignInError for a request naming no user, and
    ForcedRerunRequiresAdminError for one below admin: a signed-out
    browser, a signed-in user not stored yet, or a standard or author user.
    """
    if requester is None:
        raise ForcedRerunRequiresSignInError(FORCED_RERUN_SIGN_IN_MESSAGE)
    if requester.user_type is None or not user_type_meets_minimum(
        requester.user_type, UserType.ADMIN
    ):
        raise ForcedRerunRequiresAdminError(FORCED_RERUN_ADMIN_MESSAGE)


class ReportRunRecordsNotConfiguredError(ReportStorageError):
    """A request named its user, but the service records no users' runs."""


class ReportRunNotRecordedError(RuntimeError):
    """The simulation service started the run, but the user's request wasn't recorded.

    The run exists, so the caller reads it rather than asking again; asking
    again records it once the simulation service finds runs by key, since
    the request then ends on the same run. ``report_id``, ``run_id`` (a
    report run, or a budget window's budget-window run) and ``country_id``
    say where to read it; the error's cause says why the record failed.
    """

    def __init__(self, *, report_id: UUID, run_id: UUID, country_id: str) -> None:
        """Name the report, its run and its country."""
        super().__init__(
            f"The simulation service started run {run_id} of report "
            f"{report_id}, but the request could not be recorded for its user. "
            f"Read it with GET /v2/reports/{report_id}?country_id={country_id}"
            f"&run_id={run_id}."
        )
        self.report_id = report_id
        self.run_id = run_id
        self.country_id = country_id


class RerunReportUnreadableError(RuntimeError):
    """The simulation service started the report's run, but it can't be answered.

    Either the report could not be read back with the run the answer named
    (``run_id``), and the error's cause says why, or a budget window's answer
    named no budget-window run (``run_id`` None, and no cause). The run
    exists, so the caller reads the report rather than running it again;
    ``report_id`` and ``country_id`` say where.
    """

    def __init__(
        self, *, report_id: UUID, run_id: UUID | None, country_id: str
    ) -> None:
        """Name the report, its run and its country."""
        failure = (
            "its answer named no budget-window run"
            if run_id is None
            else "the report could not be read back"
        )
        super().__init__(
            f"The simulation service started a run of report {report_id} in "
            f"country {country_id!r}, but {failure}"
        )
        self.report_id = report_id
        self.run_id = run_id
        self.country_id = country_id


def require_report(
    rows: StoredReportRows | None, *, report_id: UUID, country_id: str
) -> StoredReportRows:
    """Return the report's rows, or raise StoredReportNotFoundError for None."""
    if rows is None:
        msg = f"Report {report_id} was not found in country {country_id!r}"
        raise StoredReportNotFoundError(msg)
    return rows


def require_report_run(run: RunT | None, *, report_id: UUID, run_id: UUID) -> RunT:
    """Return the report's run, or raise ReportRunNotFoundError for None."""
    if run is None:
        msg = f"Report {report_id} has no run {run_id}"
        raise ReportRunNotFoundError(msg)
    return run


def require_reform_run(report_run: ReportRun) -> UUID:
    """Return the reform simulation run an economy report run compares.

    Raise EconomyResultUnreadableError for a run with only a baseline.
    """
    if report_run.reform_simulation_run_id is None:
        msg = "the report run names no reform simulation run"
        raise EconomyResultUnreadableError(msg)
    return report_run.reform_simulation_run_id
