"""Send API v1's requests to the simulation service through its generated client.

``policyengine-api-simulation-client`` is generated from the simulation
service's OpenAPI document. ``pyproject.toml`` pins it to a release whose
request models hold every field API v1 sends. Each ``post_`` function here
sends one route's request:

1. it adds API v1's installed versions to the body its caller builds
   (``with_installed_versions``), and builds the route's generated request
   model from that (``from_dict``);
2. the route's generated operation builds the request from that model: its
   method, path, JSON body and content type;
3. it checks that the JSON body is exactly the body API v1 built
   (``send_request_with_body``). A generated model keeps only the fields it
   defines, so a field the pinned release lacks, at the top level or nested,
   would otherwise be left out of the request without an error; it raises
   ValueError instead, before sending;
4. it sends the request on ``http_client``, which
   ``simulation_service_http_client``
   (``policyengine_api.libs.simulation_service_answers``) builds with the
   service's base URL, gateway credentials, request and observability ID
   headers, transport and instrumentation;
5. it returns the answer's status and body unread. The calling module reads
   them.

API v1 and API v2 requests both run on the .py version API v1 is deployed
with. So every request names that version and the version of the country
package it installs, the two versions ``SimulationEntrypointClient`` sends on
API v1's own jobs. The simulation service runs that version's worker, or
refuses the request when it has none. A request naming no version would run
on the service's newest one, which a deployment of the service alone can move
ahead of API v1's.

Each generated operation builds its request with ``_get_kwargs``, and these
functions call it rather than the operation's ``sync_detailed``. The
generated package treats ``_get_kwargs`` as private, so a regenerated client
could rename it; the exact pin keeps it, and the tests below show the
requests it builds.
``sync_detailed`` also parses the answer, and raises on a body that isn't
JSON or isn't the shape the route documents, and on a status
``http.HTTPStatus`` doesn't name. API v1 reads those answers itself: a
created record whose answer can't be read, and a 503 that a front end
answers in the service's place, are different errors. The generated parsers
also document only 201 for a created report or re-run, while API v1 reads a
202 as created too.

``tests/unit/libs/test_simulation_requests_name_versions.py`` checks that
every ``post_`` function names the installed versions.
``tests/unit/libs/test_simulation_generated_client.py`` checks that each
request is the one API v1 builds by hand and the one the generated operation
builds, and ``tests/unit/libs/test_simulation_reports_without_runs.py`` does
the same for ``POST /reports/without-run``; run those tests when moving the
pin.

To call another of the simulation service's routes, add a ``post_`` function
here that names the installed versions, builds the request with that route's
generated operation and request model, checks a JSON body with
``send_request_with_body`` and sends a request without one with
``send_operation_request``. The detailed-save API's POST
routes call their functions through ``send_to_simulation_service``
(``policyengine_api.libs.simulation_service_answers``), which sorts transport
errors by whether the service may have created a record.

API v1 still sends two kinds of request to the simulation service by hand:
the v1 economy routes' ``SimulationEntrypointClient``
(``policyengine_api.libs.simulation_entrypoint``), and the model catalog
publication's ``GET /versions`` (``fetch_simulation_versions`` in
``policyengine_api.data.v2.catalog.spm_availability``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from policyengine_api_simulation_client.api.default.create_household_run_calculations import (  # noqa: E501  # a module path can't be split across lines
    _get_kwargs as household_run_calculations_request_arguments,
)
from policyengine_api_simulation_client.api.default.create_report import (
    _get_kwargs as report_request_arguments,
)
from policyengine_api_simulation_client.api.default.create_report_without_run import (
    _get_kwargs as report_without_run_request_arguments,
)
from policyengine_api_simulation_client.api.default.create_simulation import (
    _get_kwargs as simulation_request_arguments,
)
from policyengine_api_simulation_client.api.default.rerun_report import (
    _get_kwargs as report_rerun_request_arguments,
)
from policyengine_api_simulation_client.api.default.submit_household_calculation import (  # noqa: E501  # a module path can't be split across lines
    _get_kwargs as household_calculation_request_arguments,
)
from policyengine_api_simulation_client.models import (
    BudgetWindowReportRequest,
    EconomyReportRequest,
    EconomySimulationRequest,
    HouseholdCalculationRequest,
    HouseholdReportRequest,
    HouseholdRunCalculationRequest,
    InlineHouseholdCalculationRequest,
    ReportRerunRequest,
)

from policyengine_api.constants import COUNTRY_PACKAGE_VERSIONS, POLICYENGINE_VERSION
from policyengine_api.libs.simulation_service_answers import SimulationAnswer

if TYPE_CHECKING:
    from uuid import UUID

    import httpx

# The generated model of each kind of report sent to POST /reports and
# POST /reports/without-run, by the body's report_type.
REPORT_REQUEST_MODELS: dict[
    str,
    type[EconomyReportRequest | BudgetWindowReportRequest | HouseholdReportRequest],
] = {
    "economy": EconomyReportRequest,
    "budget_window": BudgetWindowReportRequest,
    "household": HouseholdReportRequest,
}


# A field one body has and the other doesn't.
_ABSENT = object()


def with_installed_versions(body: dict[str, Any], country_id: str) -> dict[str, Any]:
    """Return ``body`` naming the versions API v1 is deployed with.

    They are its .py version and the version of ``country_id``'s package that
    release installs.
    """
    return {
        **body,
        "policyengine_version": POLICYENGINE_VERSION,
        "country_package_version": COUNTRY_PACKAGE_VERSIONS[country_id],
    }


def send_operation_request(
    http_client: httpx.Client, request_arguments: dict[str, Any]
) -> SimulationAnswer:
    """Send the request a generated operation built; return its status and body.

    ``request_arguments`` is what the operation's ``_get_kwargs`` returns.
    Raise httpx.HTTPError when no answer arrives, and GatewayAuthError when
    the gateway token cannot be fetched.
    """
    response = http_client.request(**request_arguments)
    return SimulationAnswer(status_code=response.status_code, content=response.content)


def send_request_with_body(
    http_client: httpx.Client,
    request_arguments: dict[str, Any],
    body: dict[str, Any],
) -> SimulationAnswer:
    """Send the request once its JSON body is exactly ``body``; return the answer.

    ``body`` is the body API v1 built, and ``request_arguments`` what the
    generated operation built from its model. Raise ValueError, naming each
    top-level field that differs, before sending anything, when the
    generated request would leave out, add or change any field, nested or
    not. Otherwise raise what ``send_operation_request`` raises.
    """
    generated_body: dict[str, Any] = request_arguments["json"]
    changed_fields = sorted(
        name
        for name in body.keys() | generated_body.keys()
        if body.get(name, _ABSENT) != generated_body.get(name, _ABSENT)
    )
    if changed_fields:
        msg = (
            "The simulation service's generated client would not send these "
            f"fields as API v1 built them: {', '.join(changed_fields)}"
        )
        raise ValueError(msg)
    return send_operation_request(http_client, request_arguments)


def post_household_calculation(
    http_client: httpx.Client, body: dict[str, Any]
) -> SimulationAnswer:
    """Send one household calculation (``POST /household-calculations``).

    A body naming a ``household`` given in the request, which the simulation
    service also reads to tell the two apart, is built with the generated
    ``InlineHouseholdCalculationRequest``, and one naming a stored household
    with ``HouseholdCalculationRequest``. Raise what
    ``send_request_with_body`` raises.
    """
    body = with_installed_versions(body, body["country"])
    request = (
        InlineHouseholdCalculationRequest.from_dict(body)
        if "household" in body
        else HouseholdCalculationRequest.from_dict(body)
    )
    return send_request_with_body(
        http_client, household_calculation_request_arguments(body=request), body
    )


def post_simulation(
    http_client: httpx.Client, body: dict[str, Any]
) -> SimulationAnswer:
    """Send one economy simulation (``POST /simulations``).

    Raise what ``send_request_with_body`` raises.
    """
    body = with_installed_versions(body, body["country"])
    request = EconomySimulationRequest.from_dict(body)
    return send_request_with_body(
        http_client, simulation_request_arguments(body=request), body
    )


def post_report(http_client: httpx.Client, body: dict[str, Any]) -> SimulationAnswer:
    """Send one economy report, budget window or household report (``POST /reports``).

    The body's ``report_type``, which the simulation service's route also
    reads to tell them apart, selects its generated model. Raise what
    ``send_request_with_body`` raises.
    """
    body = with_installed_versions(body, body["country"])
    request = REPORT_REQUEST_MODELS[body["report_type"]].from_dict(body)
    return send_request_with_body(
        http_client, report_request_arguments(body=request), body
    )


def post_report_without_run(
    http_client: httpx.Client, body: dict[str, Any]
) -> SimulationAnswer:
    """Find or create a report, starting no run (``POST /reports/without-run``).

    The body is the one ``post_report`` sends for the same report, and its
    ``report_type`` selects its generated model. Raise what
    ``send_request_with_body`` raises.
    """
    body = with_installed_versions(body, body["country"])
    request = REPORT_REQUEST_MODELS[body["report_type"]].from_dict(body)
    return send_request_with_body(
        http_client, report_without_run_request_arguments(body=request), body
    )


def post_report_rerun(
    http_client: httpx.Client,
    country_id: str,
    report_id: UUID,
    body: dict[str, Any],
) -> SimulationAnswer:
    """Send one re-run of a stored report (``POST /reports/{report_id}/runs``).

    The body names no country, so ``country_id`` is the report's. Raise what
    ``send_request_with_body`` raises.
    """
    body = with_installed_versions(body, country_id)
    request = ReportRerunRequest.from_dict(body)
    return send_request_with_body(
        http_client, report_rerun_request_arguments(report_id, body=request), body
    )


def post_household_run_calculations(
    http_client: httpx.Client,
    country_id: str,
    report_id: UUID,
    report_run_id: UUID,
    body: dict[str, Any],
) -> SimulationAnswer:
    """Ask for extra calculations of a household report's run.

    The route is ``POST
    /reports/{report_id}/runs/{report_run_id}/household-calculations``. The
    body names no country, so ``country_id`` is the report's. Raise what
    ``send_request_with_body`` raises.
    """
    body = with_installed_versions(body, country_id)
    request = HouseholdRunCalculationRequest.from_dict(body)
    return send_request_with_body(
        http_client,
        household_run_calculations_request_arguments(
            report_id, report_run_id, body=request
        ),
        body,
    )
