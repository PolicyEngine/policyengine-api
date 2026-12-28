"""Answers to the failures of every route that creates a report.

``POST /v2/reports`` creates a report, and ``POST
/v2/user-reports/{user_report_id}/households`` creates a household report
for a link; both go through the stored-report service, which records the
request for its user and reads the report back. A report the simulation
service created is named in the answer when it can't be read back, when its
request could not be recorded, or when the service failed its run, so the
caller reads it rather than creating it again.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar

from policyengine_api.fastapi_routes.v2.errors_support import (
    BEARER_CHALLENGE,
    V2ErrorMapping,
    v2_error_response,
)
from policyengine_api.fastapi_routes.v2.reports.response_models import (
    CreatedReportUnreadableResponse,
    ReportRunNotRecordedResponse,
    UnavailableAfterReportCreatedResponse,
)
from policyengine_api.fastapi_routes.v2.simulation_resources_support import (
    SUBMISSION_ERROR_MAPPINGS,
    SUBMISSION_REFUSALS,
    created_record_unreadable_answer,
    unavailable_after_creation_answer,
)
from policyengine_api.services.v2.identity.validators import (
    StandardUserRequiresSignInError,
)
from policyengine_api.services.v2.report_run_records.validators import (
    ReportRunRecordStorageError,
)
from policyengine_api.services.v2.simulation_service.types import (
    SimulationServiceUnavailableError,
)
from policyengine_api.services.v2.stored_reports.budget_window_results.types import (
    BudgetWindowResultUnreadableError,
)
from policyengine_api.services.v2.stored_reports.economy_results.types import (
    EconomyResultUnreadableError,
)
from policyengine_api.services.v2.stored_reports.household_results.types import (
    HouseholdResultUnreadableError,
)
from policyengine_api.services.v2.stored_reports.output_files.types import (
    SimulationOutputColumnMissingError,
    SimulationOutputGoneError,
    SimulationOutputStorageError,
    SimulationOutputUnreadableError,
)
from policyengine_api.services.v2.stored_reports.survey_households.validators import (
    ReportRunNotSucceededError,
    SurveyHouseholdsNotAvailableError,
)
from policyengine_api.services.v2.stored_reports.validators import (
    BudgetWindowYearNotFoundError,
    CliffsNotAvailableError,
    CreatedReportUnreadableError,
    ForcedRerunRequiresAdminError,
    ForcedRerunRequiresSignInError,
    NotABudgetWindowError,
    ReportRunNotFoundError,
    ReportRunNotRecordedError,
    ReportStorageError,
    StoredReportNotFoundError,
    VariablesNotAvailableError,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from uuid import UUID

    from starlette.responses import JSONResponse

# Refusals a caller can act on carry their own message and are not logged.
REPORT_REFUSALS: tuple[type[Exception], ...] = (
    StoredReportNotFoundError,
    ReportRunNotFoundError,
    BudgetWindowYearNotFoundError,
    ForcedRerunRequiresAdminError,
    CliffsNotAvailableError,
    VariablesNotAvailableError,
    NotABudgetWindowError,
    SurveyHouseholdsNotAvailableError,
    SimulationOutputColumnMissingError,
    ReportRunNotSucceededError,
    SimulationOutputGoneError,
    *SUBMISSION_REFUSALS,
)
REPORT_ERROR_MAPPINGS = (
    V2ErrorMapping(
        (
            StoredReportNotFoundError,
            ReportRunNotFoundError,
            BudgetWindowYearNotFoundError,
        ),
        404,
    ),
    V2ErrorMapping((ForcedRerunRequiresAdminError,), 403),
    V2ErrorMapping(
        (CliffsNotAvailableError, VariablesNotAvailableError, NotABudgetWindowError),
        422,
    ),
    # A read of a report run's survey households.
    V2ErrorMapping(
        (SurveyHouseholdsNotAvailableError, SimulationOutputColumnMissingError),
        422,
        code="survey_households_not_available",
    ),
    V2ErrorMapping((ReportRunNotSucceededError,), 409, code="report_run_not_succeeded"),
    V2ErrorMapping((SimulationOutputGoneError,), 410, code="simulation_output_gone"),
    *SUBMISSION_ERROR_MAPPINGS,
    V2ErrorMapping(
        (
            EconomyResultUnreadableError,
            HouseholdResultUnreadableError,
            BudgetWindowResultUnreadableError,
            SimulationOutputUnreadableError,
        ),
        500,
        "The report's stored result cannot be read",
    ),
    # SUBMISSION_ERROR_MAPPINGS answers a missing v2 database configuration.
    V2ErrorMapping(
        (
            ReportStorageError,
            ReportRunRecordStorageError,
            SimulationOutputStorageError,
        ),
        503,
        "V2 report storage is unavailable",
    ),
)

CreatedT = TypeVar("CreatedT")


def report_read_path(report_id: UUID, country_id: str, run_id: UUID) -> str:
    """Return the path that reads the report with its run ``run_id``."""
    return f"/v2/reports/{report_id}?country_id={country_id}&run_id={run_id}"


def requester_refused(
    error: StandardUserRequiresSignInError | ForcedRerunRequiresSignInError,
) -> JSONResponse:
    """Answer a browser credential naming a signed-in user, as user routes do."""
    return v2_error_response(
        401, str(error), headers={"WWW-Authenticate": BEARER_CHALLENGE}
    )


def report_run_not_recorded_answer(error: ReportRunNotRecordedError) -> JSONResponse:
    """Answer a run whose request could not be recorded with 503 naming the run.

    The failure logged is the record's own, the error's cause.
    """
    cause = error.__cause__
    return unavailable_after_creation_answer(
        "v2_report_run_not_recorded",
        cause if isinstance(cause, Exception) else error,
        ReportRunNotRecordedResponse(
            message=str(error),
            report_id=error.report_id,
            run_id=error.run_id,
        ),
    )


def answer_report_creation(create: Callable[[], CreatedT]) -> CreatedT | JSONResponse:
    """Run ``create``, answering the failures that name the report it created.

    A report the simulation service created answers 502 with its
    ``report_id`` and ``run_id`` when it cannot be read back, and 503 with
    its ``report_id`` when the service failed its run; one whose request
    could not be recorded for its user answers 503 with its ``report_id``
    and ``run_id``. A requester's unauthenticated credential naming a
    signed-in user answers 401. Every other failure is raised, for the
    route's error mappings to answer.
    """
    try:
        return create()
    except StandardUserRequiresSignInError as error:
        return requester_refused(error)
    except ReportRunNotRecordedError as error:
        return report_run_not_recorded_answer(error)
    except CreatedReportUnreadableError as error:
        read_path = report_read_path(error.report_id, error.country_id, error.run_id)
        return created_record_unreadable_answer(
            "v2_created_report_unreadable",
            error,
            CreatedReportUnreadableResponse(
                message=(
                    f"The simulation service created report {error.report_id}, "
                    f"but it could not be read back. Read it with GET {read_path} "
                    "rather than submitting it again."
                ),
                report_id=error.report_id,
                run_id=error.run_id,
            ),
        )
    except SimulationServiceUnavailableError as error:
        if error.created_record_id is None:
            raise
        return unavailable_after_creation_answer(
            "v2_report_unavailable_after_creation",
            error,
            UnavailableAfterReportCreatedResponse(
                message=str(error), report_id=error.created_record_id
            ),
        )
