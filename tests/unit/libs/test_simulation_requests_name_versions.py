"""Every API v2 request to the simulation service names API v1's versions.

API v1 and API v2 requests both run on the .py version API v1 is deployed
with, so each names that version and the version of the country package it
installs. A request naming none would run on the simulation service's newest
version, which can be ahead of API v1's.
"""

from __future__ import annotations

import importlib.util
import inspect
import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from policyengine_api.libs import simulation_service_operations
from policyengine_api.libs.simulation_household_calculations import (
    household_calculation_request,
)
from policyengine_api.libs.simulation_household_run_calculations import (
    household_run_calculations_request,
)
from policyengine_api.libs.simulation_report_reruns import report_rerun_request
from policyengine_api.libs.simulation_reports import (
    SimulationServiceReportClient,
    budget_window_request,
    household_report_request,
    report_request,
    simulation_request,
)
from policyengine_api.libs.simulation_service_operations import (
    post_household_calculation,
    post_household_run_calculations,
    post_report,
    post_report_rerun,
    post_report_without_run,
    post_simulation,
)
from tests.unit.libs.test_simulation_budget_window_reports import window_input
from tests.unit.libs.test_simulation_generated_client import inline_calculation_input
from tests.unit.libs.test_simulation_household_report_requests import (
    household_report_input,
)
from tests.unit.libs.test_simulation_household_run_calculations import (
    calculations_input,
)
from tests.unit.libs.test_simulation_report_reruns import rerun_input
from tests.unit.libs.test_simulation_reports import report_input, simulation_input
from tests.unit.v2.household_calculation_support import calculation_input

if TYPE_CHECKING:
    from collections.abc import Callable

    from policyengine_api.libs.simulation_service_answers import SimulationAnswer

SIMULATION_URL = "https://simulation.example.test"
POLICYENGINE_VERSION = "9.8.7"
COUNTRY_PACKAGE_VERSIONS = {"us": "1.2.3", "uk": "4.5.6"}


@dataclass(frozen=True)
class Operation:
    """One request API v1 sends, its country, and the body its caller builds."""

    function: Callable[..., SimulationAnswer]
    country: str
    body: dict[str, Any]
    path_arguments: tuple[Any, ...] = ()


RERUN = rerun_input()
EXTRA_CALCULATIONS = calculations_input()
OPERATIONS = {
    "a stored household's calculation": Operation(
        post_household_calculation,
        "us",
        household_calculation_request(calculation_input()),
    ),
    "a given household's calculation": Operation(
        post_household_calculation,
        "us",
        household_calculation_request(inline_calculation_input()),
    ),
    "a simulation": Operation(
        post_simulation, "uk", simulation_request(simulation_input())
    ),
    "an economy report": Operation(post_report, "us", report_request(report_input())),
    "a budget window": Operation(
        post_report, "us", budget_window_request(window_input())
    ),
    "a household report": Operation(
        post_report, "uk", household_report_request(household_report_input())
    ),
    "a report without a run": Operation(
        post_report_without_run, "us", report_request(report_input())
    ),
    "a re-run": Operation(
        post_report_rerun,
        RERUN.country_id,
        report_rerun_request(RERUN),
        (RERUN.country_id, RERUN.report_id),
    ),
    "a household run's extra calculations": Operation(
        post_household_run_calculations,
        EXTRA_CALCULATIONS.country_id,
        household_run_calculations_request(EXTRA_CALCULATIONS),
        (
            EXTRA_CALCULATIONS.country_id,
            EXTRA_CALCULATIONS.report_id,
            EXTRA_CALCULATIONS.report_run_id,
        ),
    ),
}


@pytest.fixture(autouse=True)
def installed_versions(monkeypatch):
    """Install versions that differ from every real release's."""
    monkeypatch.setattr(
        simulation_service_operations, "POLICYENGINE_VERSION", POLICYENGINE_VERSION
    )
    monkeypatch.setattr(
        simulation_service_operations,
        "COUNTRY_PACKAGE_VERSIONS",
        COUNTRY_PACKAGE_VERSIONS,
    )


class RecordingTransport(httpx.MockTransport):
    """Answer every request 201, keeping the JSON bodies sent."""

    def __init__(self) -> None:
        self.bodies: list[dict[str, Any]] = []
        super().__init__(self._answer)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.bodies.append(json.loads(request.content))
        return httpx.Response(201, json={})


def sent_body(operation: Operation) -> dict[str, Any]:
    """Return the JSON body the operation's function sends."""
    transport = RecordingTransport()
    http_client = httpx.Client(base_url=SIMULATION_URL, transport=transport)
    operation.function(http_client, *operation.path_arguments, operation.body)
    (body,) = transport.bodies
    return body


def versioned_body(operation: Operation) -> dict[str, Any]:
    """Return the caller's body naming the installed versions."""
    return {
        **operation.body,
        "policyengine_version": POLICYENGINE_VERSION,
        "country_package_version": COUNTRY_PACKAGE_VERSIONS[operation.country],
    }


def test_every_function_that_sends_a_request_is_checked_here() -> None:
    sending_functions = {
        name
        for name, _function in inspect.getmembers(
            simulation_service_operations, inspect.isfunction
        )
        if name.startswith("post_")
    }

    assert sending_functions == {
        operation.function.__name__ for operation in OPERATIONS.values()
    }


@pytest.mark.parametrize("case", list(OPERATIONS))
def test_a_request_names_the_installed_versions(case: str) -> None:
    operation = OPERATIONS[case]

    assert sent_body(operation) == versioned_body(operation)


@pytest.mark.parametrize("country", ["us", "uk"])
def test_a_rerun_and_extra_calculations_name_their_own_countrys_package(
    country: str,
) -> None:
    """Their bodies name no country, so the caller's country is passed on."""
    transport = RecordingTransport()
    client = SimulationServiceReportClient(
        httpx.Client(base_url=SIMULATION_URL, transport=transport)
    )

    # The empty answer can't be read; only the requests matter here.
    with pytest.raises(Exception, match="could not be read"):
        client.rerun_report(rerun_input(country_id=country))
    with pytest.raises(Exception, match="could not be read"):
        client.create_household_run_calculations(calculations_input(country_id=country))

    assert [body["country_package_version"] for body in transport.bodies] == [
        COUNTRY_PACKAGE_VERSIONS[country]
    ] * 2


def test_rule_proof_requests_name_the_installed_version() -> None:
    """The check rejects a request naming no version and accepts one that does."""
    fixtures = (
        Path(__file__).parents[3]
        / "rules/fixtures/api.simulation-service.requests-name-the-installed-version"
    )

    def report_sent_by(module_name: str) -> Operation:
        specification = importlib.util.spec_from_file_location(
            module_name, fixtures / f"{module_name}.py"
        )
        module = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(module)
        return Operation(module.post_report, "us", report_request(report_input()))

    bad = report_sent_by("bad_operations")
    good = report_sent_by("good_operations")

    assert sent_body(bad) != versioned_body(bad)
    assert sent_body(good) == versioned_body(good)
