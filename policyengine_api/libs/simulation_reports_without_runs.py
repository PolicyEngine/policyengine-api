"""Find or create the saved-record migration's reports, starting no run (D4 · 1).

The one-time saved-record migration gives each saved report of a region that
holds only an API v1 report output the API v2 report the simulation service finds or
creates for that output's definition. ``SimulationServiceReportSubmitter``
sends the definition to the service's ``POST /reports/without-run``
(D4 · 0). The route looks the report up by the key ``POST /reports`` uses,
and creates the report and its simulations when none matches, but starts no
run: app v3 starts a report's first run through
``POST /v2/reports/{report_id}/runs`` when someone opens it.

The request body is the one API v1's ``POST /v2/reports`` sends the service
for the same report, built from the same creation inputs by
``policyengine_api.libs.simulation_reports``. An economy report asks for no
cliff impacts, which this route refuses.

The route finds a report it created by its definition, so sending the same
definition again creates nothing more. Every answer but a found or created
report and a refusal therefore raises ReportSubmissionUnavailableError, which
leaves the saved report on its API v1 reference for the command's next run to
send again: the service unreachable, unavailable or failing, a proxy's answer
in its place, an answer lost after the request was sent, a created answer
that can't be read, or a 400 about the version API v1 names
(``VERSION_REFUSAL_CODES``), which is about no report. Such an error names
the status, and the service's code when that is a fixed identifier, but the
service's reason only for that 400: another's may be an exception's text. Any
other 400, or a 422,
raises ReportSubmissionRefusedError with that code, or the status without
one, and the service's reason. A definition the creation inputs refuse is
refused before anything is sent.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import ValidationError

from policyengine_api.libs.simulation_service_answers import (
    CREATED_STATUSES,
    REFUSAL_STATUSES,
    VERSION_REFUSAL_CODES,
    AnswerModel,
    Refusal,
    SimulationAnswer,
    fixed_identifier_code,
    parsed_body,
    refusal_reason,
    send_to_simulation_service,
    simulation_service_http_client,
    status_and_code,
)
from policyengine_api.libs.simulation_service_operations import (
    post_report_without_run,
)
from policyengine_api.services.v2.saved_record_migration.types import (
    ApiV2ReportKind,
)
from policyengine_api.services.v2.saved_record_migration.validators import (
    ReportSubmissionRefusedError,
    ReportSubmissionUnavailableError,
)
from policyengine_api.services.v2.simulation_service.types import (
    BudgetWindowReportCreationInput,
    EconomyReportCreationInput,
    HouseholdReportCreationInput,
    SimulationServiceAnswerUnreadableError,
    SimulationServiceUnavailableError,
)

if TYPE_CHECKING:
    import httpx

    from policyengine_api.services.v2.saved_record_migration.types import (
        ApiV2ReportDefinition,
        PolicySide,
    )

# The route's path, which tests check requests against. The generated
# operation holds its own copy, which it sends the request to.
REPORTS_WITHOUT_RUN_PATH = "/reports/without-run"
# The code of a definition the creation inputs refuse before it is sent.
INVALID_REPORT_DEFINITION = "invalid_report_definition"
# What to do after an answer lost once the request may have arrived.
SEND_AGAIN = "Running the command again finds the report it created by its definition."
NO_READABLE_REASON = "the simulation service gave no readable reason"


class _ReportWithoutRun(AnswerModel):
    """The found or created report's answer, of which only its ID is read."""

    report_id: UUID


def _policy_choice(side: PolicySide) -> dict[str, UUID | None]:
    return {"policy_id": side.policy_id, "dynamic_id": side.dynamic_id}


def _invalid_fields(error: ValidationError) -> str:
    """Return each field the creation input refuses and why, on one line.

    A refusal of the whole definition, such as a budget window ending after
    the last year stored, names the definition.
    """
    return "; ".join(
        f"{'.'.join(str(part) for part in detail['loc']) or 'definition'}: "
        f"{detail['msg']}"
        for detail in error.errors()
    )


def _report_sides(
    definition: ApiV2ReportDefinition,
) -> tuple[dict[str, UUID | None], dict[str, UUID | None]]:
    """Return an economy report's or budget window's baseline and reform.

    Raise ValueError when it has no reform, which the migration never builds.
    """
    if definition.reform is None:
        msg = (
            f"the {definition.kind.value} report has no reform; the migration "
            "gives every economy report and budget window one"
        )
        raise ValueError(msg)
    return _policy_choice(definition.baseline), _policy_choice(definition.reform)


def report_without_run_request(definition: ApiV2ReportDefinition) -> dict[str, Any]:
    """Return the request body for the definition, as ``POST /v2/reports`` builds it.

    The definition is checked as API v1's report creation inputs check a
    report a caller sends. Raise ValueError for an economy report or budget
    window without a reform, which the migration never builds, and
    ReportSubmissionRefusedError when the creation inputs refuse the
    definition, such as a year outside the years the service stores.
    """
    # The project bans importing simulation_reports at module level.
    from policyengine_api.libs.simulation_reports import (
        budget_window_request,
        household_report_request,
        report_request,
    )

    try:
        if definition.kind is ApiV2ReportKind.HOUSEHOLD:
            return household_report_request(
                HouseholdReportCreationInput.model_validate(
                    {
                        "country_id": definition.country_id,
                        "kind": "household",
                        "household_id": definition.household_id,
                        "baseline": _policy_choice(definition.baseline),
                        "reform": (
                            None
                            if definition.reform is None
                            else _policy_choice(definition.reform)
                        ),
                    }
                )
            )
        baseline, reform = _report_sides(definition)
        sides_and_place = {
            "country_id": definition.country_id,
            "year": definition.year,
            "region_code": definition.region_code,
            "baseline": baseline,
            "reform": reform,
        }
        if definition.kind is ApiV2ReportKind.BUDGET_WINDOW:
            return budget_window_request(
                BudgetWindowReportCreationInput.model_validate(
                    {
                        **sides_and_place,
                        "kind": "budget_window",
                        "budget_window_size": definition.budget_window_size,
                    }
                )
            )
        return report_request(
            EconomyReportCreationInput.model_validate(
                {**sides_and_place, "kind": "economy"}
            )
        )
    except ValidationError as error:
        msg = f"the report's definition isn't valid: {_invalid_fields(error)}"
        raise ReportSubmissionRefusedError(INVALID_REPORT_DEFINITION, msg) from error


def _refusal_text(answer: SimulationAnswer) -> str:
    try:
        return refusal_reason(Refusal.model_validate_json(answer.content))
    except ValidationError:
        return NO_READABLE_REASON


def _found_or_created_report_id(answer: SimulationAnswer) -> UUID:
    """Return the ID the answer names, or raise for any other answer."""
    if answer.status_code in CREATED_STATUSES:
        try:
            return _ReportWithoutRun.model_validate_json(answer.content).report_id
        except ValidationError as error:
            msg = (
                f"its answer naming the report can't be read ({answer.status_code}); "
                "running the command again finds the report by its definition"
            )
            raise ReportSubmissionUnavailableError(msg) from error
    code = fixed_identifier_code(parsed_body(answer))
    if answer.status_code == HTTPStatus.BAD_REQUEST and code in VERSION_REFUSAL_CODES:
        msg = (
            "it can't calculate on the version API v1 is deployed with "
            f"({status_and_code(answer.status_code, code)}: "
            f"{_refusal_text(answer)}); running the command again once it can "
            "finds or creates the report by its definition"
        )
        raise ReportSubmissionUnavailableError(msg)
    if answer.status_code in REFUSAL_STATUSES:
        raise ReportSubmissionRefusedError(
            code or str(answer.status_code), _refusal_text(answer)
        )
    msg = (
        f"it answered {status_and_code(answer.status_code, code)}; running the "
        "command again finds or creates the report by its definition"
    )
    raise ReportSubmissionUnavailableError(msg)


class SimulationServiceReportSubmitter:
    """Finds or creates the migration's reports through the simulation service."""

    def __init__(self, http_client: httpx.Client) -> None:
        """Send requests on ``http_client``, which names the service's base URL."""
        self._http_client = http_client

    @classmethod
    def from_environment(
        cls, *, transport: httpx.BaseTransport | None = None
    ) -> SimulationServiceReportSubmitter:
        """Build the submitter on the configured Cloud Run simulation service.

        Raise SimulationServiceUnavailableError when
        ``SIMULATION_ENTRYPOINT_URL`` is missing or invalid, or the gateway
        credentials (``GATEWAY_AUTH_*``) are partly set, or required but
        unset. ``transport`` replaces the simulation transport, for tests.
        """
        return cls(simulation_service_http_client(transport=transport))

    def close(self) -> None:
        """Close the HTTP client; the submitter sends nothing afterwards."""
        self._http_client.close()

    def find_or_create_report(self, definition: ApiV2ReportDefinition) -> UUID:
        """Return the ID of the report the service found or created; start no run.

        Raise ReportSubmissionRefusedError when the definition is refused,
        and ReportSubmissionUnavailableError for any other answer but a
        found or created report.
        """
        body = report_without_run_request(definition)
        try:
            answer = send_to_simulation_service(
                post_report_without_run,
                self._http_client,
                body,
                submit_again_sentence=SEND_AGAIN,
            )
        except (
            SimulationServiceUnavailableError,
            SimulationServiceAnswerUnreadableError,
        ) as error:
            raise ReportSubmissionUnavailableError(str(error)) from error
        return _found_or_created_report_id(answer)
