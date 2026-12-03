"""Read what a household report's run gives beside the report's definition.

``household_report_outcome`` reads, for the report run read, the variables
each side's simulation run calculates (``household_run_variables``), and,
once the run has finished, each side's calculated household or failure
(``simulation_runs.household_result``). The report service's household read
calls it; it moved here from
``policyengine_api.services.v2.stored_reports.services``, which keeps the
rest of the read.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.data.v2.models import ReportRunStatus
from policyengine_api.services.v2.stored_reports.database_connectors import (
    reads_household_results as household_result_reads,
)
from policyengine_api.services.v2.stored_reports.household_results.transformations import (  # noqa: E501  # a module path can't be split across lines
    calculated_variables,
    household_report_failure,
)
from policyengine_api.services.v2.stored_reports.household_results.types import (
    HouseholdReportOutcome,
)
from policyengine_api.services.v2.stored_reports.household_results.validators import (
    require_household_report_result,
)

if TYPE_CHECKING:
    from sqlmodel import Session

    from policyengine_api.data.v2.models import ReportRun


def household_report_outcome(
    session: Session, run: ReportRun | None
) -> HouseholdReportOutcome:
    """Return the run's calculated variables, and its result or failure once finished.

    The variables are read whatever the run's status, since the simulation
    service records them when it creates the run. The calculated households
    are read once the run has succeeded, and each side's failure once it has
    failed. A report with no run has none of these. Raise
    HouseholdResultUnreadableError when a succeeded run's households cannot
    be read.
    """
    if run is None:
        return HouseholdReportOutcome(
            result=None, failure=None, calculated_variables=None
        )
    variables = calculated_variables(
        run,
        household_result_reads.read_household_run_variables(session, report_run=run),
    )
    result = failure = None
    if run.status in {ReportRunStatus.SUCCEEDED, ReportRunStatus.FAILED}:
        rows = household_result_reads.read_household_result_rows(
            session, report_run=run
        )
        if run.status is ReportRunStatus.SUCCEEDED:
            result = require_household_report_result(run, rows)
        else:
            failure = household_report_failure(run, rows)
    return HouseholdReportOutcome(
        result=result, failure=failure, calculated_variables=variables
    )
