"""Ask the simulation service for extra calculations of a household report's run.

``start_household_run_calculations`` is what
``SimulationServiceReportClient.create_household_run_calculations`` does: it
posts ``{"variables": [...]}``, with ``"axes"`` when the caller gave them
(each axis keeping only the fields the caller gave), to the Cloud Run
simulation service's ``POST
/reports/{report_id}/runs/{report_run_id}/household-calculations``, through
the generated client's ``create_household_run_calculations`` operation
(``post_household_run_calculations`` in
``policyengine_api.libs.simulation_service_operations``). For each side's
simulation run of the report run, the service finds the calculation of the
same variables and axes that hasn't failed, or creates one and starts its
household function call.

API v1 reads the report and its run in its country before asking, so it
never asks about a report or run it does not have. The simulation
service answers:

- 201 or 202 naming the report, its run and each side's calculation (the
  reform's null for a report of the baseline alone). One whose body cannot
  be read, or that names another report or run, is
  SimulationServiceAnswerUnreadableError;
- 409 with ``code`` and ``detail`` when the run failed
  (``report_run_failed``) or calculated on other versions than the
  request names, which are API v1's installed ones
  (``report_run_not_current``), so the report must be run again first, or
  the stored report lacks a row its runs calculate on
  (``rerun_not_supported``): SimulationServiceConflictError, with the code
  and reason. It answers 409 before writing anything, so one that cannot be
  read is SimulationServiceUnavailableError;
- 422 with its reasons when the stored report is not a household report or
  its household or policies cannot be calculated, and 400 with a code in
  ``CALLER_ROW_REFUSAL_CODES``: SimulationServiceInvalidRequestError, with
  the code and reasons. Any other 400 is the service's own state, such as
  its household function or catalog version missing while a release
  deploys, or no worker for the version API v1 names
  (``unknown_policyengine_version``): SimulationServiceUnavailableError,
  with the code and reason;
- 503 with its code when it is not configured or cannot read its manifest
  or database, before writing anything, and 401, 403, 404, 405, 413 or 429,
  which come before any write too: SimulationServiceUnavailableError. A 404
  is the service's state, since API v1 has just read the report and
  run.

Any other answer may follow calculations the service created: an answer
lost after the request may have been sent, a proxy's 502 or 504 and a 503
that cannot be read (SimulationServiceAnswerUnreadableError), a 500
(SimulationServiceInternalError), and any other status
(SimulationServiceAnswerUnreadableError). Each asks the caller to request
the same calculations again, which finds those the service created rather
than starting more.

A 400's, 409's or 422's message gives the service's code and reason, and
any other message gives the status and code, never the reason, which may be
an exception's text.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING, Any, NoReturn
from uuid import UUID

from pydantic import ValidationError

from policyengine_api.libs.simulation_service_answers import (
    CALLER_ROW_REFUSAL_CODES,
    CREATED_STATUSES,
    PROXY_STAND_IN_STATUSES,
    REFUSAL_STATUSES,
    SENT_BEFORE_ROUTE_STATUSES,
    AnswerModel,
    Refusal,
    SimulationAnswer,
    answer_lost,
    created_but_failed,
    fixed_identifier_code,
    parsed_body,
    refusal_reason,
    send_to_simulation_service,
    status_and_code,
)
from policyengine_api.services.v2.simulation_service.types import (
    CreatedHouseholdRunCalculations,
    SimulationServiceAnswerUnreadableError,
    SimulationServiceConflictError,
    SimulationServiceInternalError,
    SimulationServiceInvalidRequestError,
    SimulationServiceUnavailableError,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    import httpx

    from policyengine_api.services.v2.simulation_service.types import (
        HouseholdRunCalculationsInput,
    )

REQUEST_AGAIN = (
    "Request the same calculations again: an identical request finds those the "
    "simulation service created, rather than starting more."
)
UNREADABLE_ANSWER = (
    "The simulation service answered that it found or created the extra "
    f"calculations, but its answer could not be read. {REQUEST_AGAIN}"
)
CALCULATIONS = "extra calculations"


class _SideCalculation(AnswerModel):
    household_run_calculation_id: UUID


class _CalculationsCreated(AnswerModel):
    report_id: UUID
    report_run_id: UUID
    baseline: _SideCalculation
    reform: _SideCalculation | None


class _CalculationRefusal(Refusal):
    """A refusal's or failure's body: a reason, or each refused field, and a code."""

    code: str | None = None


def household_run_calculations_path(report_id: UUID, report_run_id: UUID) -> str:
    """Return the simulation service's path for the run's extra calculations.

    Tests check requests against it. The generated
    ``create_household_run_calculations`` operation builds its own copy,
    which it sends the request to.
    """
    return f"/reports/{report_id}/runs/{report_run_id}/household-calculations"


def household_run_calculations_request(
    request: HouseholdRunCalculationsInput,
) -> dict[str, Any]:
    """Return the simulation service's request body for the extra calculations.

    ``axes`` is sent only when the caller gave them, each axis with only the
    fields the caller gave.
    """
    # Imported here: the household calculation client is loaded on first use.
    from policyengine_api.libs.simulation_household_calculations import (
        axes_request_body,
    )

    body: dict[str, Any] = {"variables": list(request.variables)}
    if request.axes is not None:
        body["axes"] = axes_request_body(request.axes)
    return body


def _refusal(answer: SimulationAnswer) -> _CalculationRefusal | None:
    try:
        return _CalculationRefusal.model_validate_json(answer.content)
    except ValidationError:
        return None


def _status_and_code(answer: SimulationAnswer) -> str:
    """Return the answer's status and fixed-identifier code, never its reason."""
    return status_and_code(
        answer.status_code, fixed_identifier_code(parsed_body(answer))
    )


def _code_and_reason(refusal: _CalculationRefusal) -> str:
    """Return `` (code): reason``, or ``: reason`` when the service gave no code."""
    code = "" if refusal.code is None else f" ({refusal.code})"
    return f"{code}: {refusal_reason(refusal)}"


def _raise_for_refused_request(
    answer: SimulationAnswer, refusal: _CalculationRefusal
) -> NoReturn:
    """Raise the error a readable 400 or 422 means."""
    code_and_reason = _code_and_reason(refusal)
    if (
        answer.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        or refusal.code in CALLER_ROW_REFUSAL_CODES
    ):
        msg = f"The simulation service cannot calculate this run{code_and_reason}"
        raise SimulationServiceInvalidRequestError(msg)
    msg = f"The simulation service refused to calculate this run{code_and_reason}"
    raise SimulationServiceUnavailableError(msg)


def _raise_for_conflict(answer: SimulationAnswer) -> NoReturn:
    """Raise the error a 409 means: a conflict, or unavailable when unreadable."""
    refusal = _refusal(answer)
    if refusal is None or refusal.code is None:
        msg = f"The simulation service answered {answer.status_code} unreadably."
        raise SimulationServiceUnavailableError(msg)
    msg = (
        "The simulation service will not calculate this run now"
        f"{_code_and_reason(refusal)}"
    )
    raise SimulationServiceConflictError(msg)


def _raise_for_unavailable(answer: SimulationAnswer) -> NoReturn:
    """Raise the error a 503 means.

    The service's own 503 comes before it writes anything; one that cannot
    be read, such as Cloud Run's own, may follow calculations it created.
    """
    if _refusal(answer) is None:
        raise SimulationServiceAnswerUnreadableError(
            created_but_failed(CALCULATIONS, _status_and_code(answer), REQUEST_AGAIN)
        )
    msg = f"The simulation service is unavailable ({_status_and_code(answer)})."
    raise SimulationServiceUnavailableError(msg)


def _raise_for_refusal(answer: SimulationAnswer) -> NoReturn:
    """Raise the error any answer but found or created calculations means."""
    status_code = answer.status_code
    if status_code in REFUSAL_STATUSES:
        refusal = _refusal(answer)
        if refusal is None:
            msg = f"The simulation service answered {status_code} unreadably."
            raise SimulationServiceUnavailableError(msg)
        _raise_for_refused_request(answer, refusal)
    if status_code == HTTPStatus.CONFLICT:
        _raise_for_conflict(answer)
    if status_code in PROXY_STAND_IN_STATUSES:
        msg = answer_lost(f"a proxy answered {status_code} in its place", REQUEST_AGAIN)
        raise SimulationServiceAnswerUnreadableError(msg)
    if status_code == HTTPStatus.SERVICE_UNAVAILABLE:
        _raise_for_unavailable(answer)
    if status_code in SENT_BEFORE_ROUTE_STATUSES:
        msg = f"The simulation service is unavailable ({_status_and_code(answer)})."
        raise SimulationServiceUnavailableError(msg)
    msg = created_but_failed(CALCULATIONS, _status_and_code(answer), REQUEST_AGAIN)
    if status_code == HTTPStatus.INTERNAL_SERVER_ERROR:
        raise SimulationServiceInternalError(msg)
    raise SimulationServiceAnswerUnreadableError(msg)


def _require_created(
    answer: SimulationAnswer, request: HouseholdRunCalculationsInput
) -> CreatedHouseholdRunCalculations:
    """Return the calculations the answer names, once it names the request's run.

    Raise SimulationServiceAnswerUnreadableError for an answer that cannot
    be read or names another report or run.
    """
    try:
        created = _CalculationsCreated.model_validate_json(answer.content)
    except ValidationError as error:
        raise SimulationServiceAnswerUnreadableError(UNREADABLE_ANSWER) from error
    if (created.report_id, created.report_run_id) != (
        request.report_id,
        request.report_run_id,
    ):
        raise SimulationServiceAnswerUnreadableError(UNREADABLE_ANSWER)
    return CreatedHouseholdRunCalculations(
        baseline_calculation_id=created.baseline.household_run_calculation_id,
        reform_calculation_id=(
            None
            if created.reform is None
            else created.reform.household_run_calculation_id
        ),
    )


def start_household_run_calculations(
    http_client: httpx.Client,
    request: HouseholdRunCalculationsInput,
    *,
    send: Callable[[httpx.Client, str, UUID, UUID, dict[str, Any]], SimulationAnswer],
) -> CreatedHouseholdRunCalculations:
    """Have the simulation service find or start each side's calculation.

    Send through ``send`` on ``http_client``, and raise the errors the module
    docstring lists for the service's answers. A connection never made, or a
    gateway token that cannot be fetched, is
    SimulationServiceUnavailableError.
    """
    answer = send_to_simulation_service(
        lambda client, body: send(
            client,
            request.country_id,
            request.report_id,
            request.report_run_id,
            body,
        ),
        http_client,
        household_run_calculations_request(request),
        submit_again_sentence=REQUEST_AGAIN,
    )
    if answer.status_code in CREATED_STATUSES:
        return _require_created(answer, request)
    _raise_for_refusal(answer)
