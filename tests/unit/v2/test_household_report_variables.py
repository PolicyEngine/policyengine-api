"""A household report's list of variables: its limits, its checks, what is sent.

Creating a household report (``POST /v2/reports``, kind ``household``) or
running one again (``POST /v2/reports/{id}/runs``) may list the variables each
side's run calculates (``variables``). Leaving the list out, or null,
calculates every variable, as every household report did before. A list holds
1 to 10,000 distinct names of 1 to 255 characters with no NUL character, as
``/v2/household-calculations`` takes them, except that an empty list is
refused: a household run records the variables it calculated, and an empty
record would read back as every variable. Each name must be a variable of the
running catalog version, checked after the household, policies and dynamics.
Only a household report takes a list. Both routes take bodies of up to 1 MiB,
so a list of the most names fits.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pytest
from pydantic import BaseModel, ValidationError

from policyengine_api.fastapi_routes.v2.reports.run_models import (
    ReportRerunRequest,
)
from policyengine_api.libs.simulation_report_reruns import report_rerun_request
from policyengine_api.libs.simulation_reports import household_report_request
from policyengine_api.services.v2.dynamics.validators import DynamicNotFoundError
from policyengine_api.services.v2.household_calculations.validators import (
    HouseholdCalculationStorageError,
    HouseholdCalculationVariablesUnknownError,
)
from policyengine_api.services.v2.simulation_service.services import (
    SimulationSubmissionService,
)
from policyengine_api.services.v2.simulation_service.types import (
    HouseholdReportCreationInput,
    ReportRerunInput,
    StartedReportRun,
)
from policyengine_api.services.v2.simulation_service.validators import (
    SubmissionStorageError,
)
from policyengine_api.services.v2.stored_reports.database_session import (
    StoredReportDatabaseSession,
)
from policyengine_api.services.v2.stored_reports.services import V2StoredReportService
from tests.unit.v2.report_run_support import FakeReportRunService
from tests.unit.v2.stored_report_support import (
    REPORT_ID,
    FakeReportService,
    report_route_client,
)
from tests.unit.v2.test_household_report_reads import (
    current_versions,
    sessions,  # noqa: F401  # the fixture the service tests use
    store_economy_report,
    store_household_report,
    succeeded_run,
)
from tests.unit.v2.test_household_report_routes import (
    household_body,
    household_report_read,
)
from tests.unit.v2.test_household_report_submissions import (
    RecordingHouseholdReportService,
    StoredHouseholds,
    household_report_input,
    unconfigured_client,
)
from tests.unit.v2.test_simulation_submissions import (
    SERVED_COUNTRIES,
    STORED_POLICY_ID,
    StoredCountries,
    StoredDynamics,
    StoredPolicies,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

REPORTS = "/v2/reports?country_id=us"
RUNS = f"/v2/reports/{REPORT_ID}/runs?country_id=us"
SUMMARY_VARIABLES = ["household_net_income", "snap", "employment_income"]
MAXIMUM_LISTED_VARIABLES = 10_000
MAXIMUM_VARIABLE_NAME_LENGTH = 255
# The most names a list may hold, each 60 characters long: about 615 KiB of
# JSON, which a body limited to 16 KiB could never carry.
LONGEST_LIST = [
    f"variable_{index:05d}_".ljust(60, "x") for index in range(MAXIMUM_LISTED_VARIABLES)
]
ONE_MEBIBYTE = 1024 * 1024
UNKNOWN_VARIABLES_ANSWER = {
    "status": "error",
    "message": (
        "The calculation lists variables the running catalog version does not "
        "have: removed_benefit, snep"
    ),
    "code": "unknown_variables",
    "unknown_variables": ["removed_benefit", "snep"],
}


def _report_fields(**changes: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "country_id": "us",
        "kind": "household",
        "household_id": "00000000-0000-0000-0000-00000000e001",
        "baseline": {},
        "reform": None,
    }
    fields.update(changes)
    return fields


def _rerun_fields(**changes: object) -> dict[str, object]:
    return dict(changes)


# Each model that takes a household report's list, and a body of that model.
MODELS = {
    "create": (HouseholdReportCreationInput, _report_fields),
    "rerun": (ReportRerunRequest, _rerun_fields),
}


def _refusals(model: type[BaseModel], fields: dict[str, object]) -> list[Any]:
    """Return the validation errors refusing ``fields``, none when they are accepted."""
    try:
        model.model_validate(fields)
    except ValidationError as refusal:
        return refusal.errors(include_url=False, include_input=False)
    return []


@pytest.mark.parametrize("model", list(MODELS))
def test_a_report_lists_its_variables_in_the_order_given(model: str) -> None:
    model_type, fields = MODELS[model]

    validated = model_type.model_validate(fields(variables=SUMMARY_VARIABLES))

    assert getattr(validated, "variables", "absent") == SUMMARY_VARIABLES


@pytest.mark.parametrize("model", list(MODELS))
@pytest.mark.parametrize("given", [{}, {"variables": None}], ids=["omitted", "null"])
def test_a_report_without_a_list_calculates_every_variable(
    model: str, given: dict[str, object]
) -> None:
    model_type, fields = MODELS[model]

    validated = model_type.model_validate(fields(**given))

    assert getattr(validated, "variables", "absent") is None


@pytest.mark.parametrize("model", list(MODELS))
def test_an_empty_list_is_refused(model: str) -> None:
    model_type, fields = MODELS[model]

    refusals = _refusals(model_type, fields(variables=[]))

    assert [refusal["type"] for refusal in refusals] == ["too_short"]
    assert refusals[0]["loc"] == ("variables",)


@pytest.mark.parametrize("model", list(MODELS))
def test_a_list_of_the_most_names_is_accepted(model: str) -> None:
    model_type, fields = MODELS[model]

    assert _refusals(model_type, fields(variables=LONGEST_LIST)) == []


@pytest.mark.parametrize("model", list(MODELS))
def test_a_list_longer_than_the_most_names_is_refused(model: str) -> None:
    model_type, fields = MODELS[model]

    refusals = _refusals(model_type, fields(variables=[*LONGEST_LIST, "snap"]))

    assert [refusal["type"] for refusal in refusals] == ["too_long"]
    assert refusals[0]["loc"] == ("variables",)


@pytest.mark.parametrize("model", list(MODELS))
def test_a_variable_listed_twice_is_refused_by_name(model: str) -> None:
    model_type, fields = MODELS[model]

    refusals = _refusals(
        model_type, fields(variables=["snap", "household_net_income", "snap"])
    )

    assert len(refusals) == 1
    assert refusals[0]["loc"] == ("variables",)
    assert "snap more than once" in refusals[0]["msg"]


@pytest.mark.parametrize("model", list(MODELS))
def test_a_name_holding_a_nul_character_is_refused(model: str) -> None:
    model_type, fields = MODELS[model]

    refusals = _refusals(model_type, fields(variables=["snap", "net\x00income"]))

    assert len(refusals) == 1
    assert refusals[0]["loc"] == ("variables",)
    assert "NUL character" in refusals[0]["msg"]


@pytest.mark.parametrize("model", list(MODELS))
@pytest.mark.parametrize(
    ("name", "refusal_type"),
    [
        ("", "string_too_short"),
        ("x" * (MAXIMUM_VARIABLE_NAME_LENGTH + 1), "string_too_long"),
    ],
    ids=["empty", "too-long"],
)
def test_a_name_the_simulation_service_cannot_take_is_refused(
    model: str, name: str, refusal_type: str
) -> None:
    model_type, fields = MODELS[model]

    refusals = _refusals(model_type, fields(variables=["snap", name]))

    assert [refusal["type"] for refusal in refusals] == [refusal_type]
    assert refusals[0]["loc"] == ("variables", 1)


def test_a_name_of_the_most_characters_is_accepted() -> None:
    name = "x" * MAXIMUM_VARIABLE_NAME_LENGTH

    assert (
        _refusals(HouseholdReportCreationInput, _report_fields(variables=[name])) == []
    )


def test_listed_variables_are_sent_to_the_simulation_service() -> None:
    report = household_report_input(variables=["snap", "household_net_income"])
    rerun = ReportRerunInput(
        country_id="us",
        report_id=REPORT_ID,
        kind="household",
        force=False,
        policy_ids=(None,),
        variables=("snap", "household_net_income"),
    )

    assert household_report_request(report)["variables"] == [
        "snap",
        "household_net_income",
    ]
    assert report_rerun_request(rerun) == {
        "force": False,
        "variables": ["snap", "household_net_income"],
    }


def test_a_report_without_a_list_sends_none() -> None:
    rerun = ReportRerunInput(
        country_id="us",
        report_id=REPORT_ID,
        kind="household",
        force=False,
        policy_ids=(None,),
    )

    assert "variables" not in household_report_request(household_report_input())
    assert report_rerun_request(rerun) == {"force": False}


@dataclass
class RunningCatalogVariables:
    """The running catalog version's variables: ``known`` in every country.

    Each check is recorded; a name outside ``known`` is refused as unknown,
    and with ``error`` every check raises it, as a catalog that cannot be
    read does.
    """

    known: frozenset[str] = frozenset(SUMMARY_VARIABLES)
    error: Exception | None = None
    checked: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)

    def require_known_variables(
        self, *, country_id: str, variables: Sequence[str]
    ) -> None:
        self.checked.append((country_id, tuple(variables)))
        if self.error is not None:
            raise self.error
        unknown = tuple(sorted(set(variables) - self.known))
        if unknown:
            raise HouseholdCalculationVariablesUnknownError(unknown)


def _submissions(
    client_factory: Any,
    variables: RunningCatalogVariables,
    *,
    dynamics: StoredDynamics | None = None,
) -> SimulationSubmissionService:
    return SimulationSubmissionService(
        countries=StoredCountries(countries=SERVED_COUNTRIES),
        households=StoredHouseholds(),
        policies=StoredPolicies(),
        dynamics=dynamics or StoredDynamics(),
        variables=variables,
        client_factory=client_factory,
    )


def test_a_household_reports_variables_are_checked_then_sent() -> None:
    client = RecordingHouseholdReportService()
    variables = RunningCatalogVariables()
    report = household_report_input(variables=SUMMARY_VARIABLES)

    _submissions(lambda: client, variables).submit_household_report(report)

    assert variables.checked == [("us", tuple(SUMMARY_VARIABLES))]
    assert client.household_reports == [report]


def test_a_household_report_listing_unknown_variables_is_refused_by_name() -> None:
    variables = RunningCatalogVariables()
    report = household_report_input(variables=["snap", "snep", "removed_benefit"])

    with pytest.raises(HouseholdCalculationVariablesUnknownError) as refused:
        _submissions(unconfigured_client, variables).submit_household_report(report)

    assert refused.value.unknown_variables == ("removed_benefit", "snep")


def test_a_household_reports_variables_are_checked_after_its_dynamics() -> None:
    variables = RunningCatalogVariables()
    dynamics = StoredDynamics()
    report = household_report_input(
        variables=["snep"],
        reform={"policy_id": str(STORED_POLICY_ID), "dynamic_id": str(REPORT_ID)},
    )

    with pytest.raises(DynamicNotFoundError):
        _submissions(
            unconfigured_client, variables, dynamics=dynamics
        ).submit_household_report(report)

    assert dynamics.asked
    assert variables.checked == []


def test_a_household_report_without_a_list_checks_no_variables() -> None:
    client = RecordingHouseholdReportService()
    variables = RunningCatalogVariables()

    _submissions(lambda: client, variables).submit_household_report(
        household_report_input()
    )

    assert variables.checked == []
    assert len(client.household_reports) == 1


def test_a_variable_check_that_cannot_read_storage_is_a_storage_failure() -> None:
    variables = RunningCatalogVariables(
        error=HouseholdCalculationStorageError(
            "V2 household calculation storage is unavailable"
        )
    )
    report = household_report_input(variables=SUMMARY_VARIABLES)

    with pytest.raises(SubmissionStorageError) as refused:
        _submissions(unconfigured_client, variables).submit_household_report(report)

    assert isinstance(refused.value.__cause__, HouseholdCalculationStorageError)


@dataclass
class RecordingRerunService:
    """The simulation service's client, recording each re-run it is sent."""

    started: StartedReportRun
    reruns: list[ReportRerunInput] = field(default_factory=list)

    def rerun_report(self, rerun: ReportRerunInput) -> StartedReportRun:
        self.reruns.append(rerun)
        return self.started


def _rerun(**changes: Any) -> ReportRerunInput:
    values: dict[str, Any] = {
        "country_id": "us",
        "report_id": REPORT_ID,
        "kind": "household",
        "force": False,
        "policy_ids": (None, STORED_POLICY_ID),
        "variables": tuple(SUMMARY_VARIABLES),
    }
    return ReportRerunInput(**{**values, **changes})


def test_a_household_reports_rerun_checks_its_variables_then_sends_them() -> None:
    client = RecordingRerunService(StartedReportRun(report_run_id=REPORT_ID))
    variables = RunningCatalogVariables()

    _submissions(lambda: client, variables).rerun_report(_rerun())

    assert variables.checked == [("us", tuple(SUMMARY_VARIABLES))]
    assert client.reruns == [_rerun()]


def test_a_rerun_listing_unknown_variables_is_refused_by_name() -> None:
    variables = RunningCatalogVariables()

    with pytest.raises(HouseholdCalculationVariablesUnknownError) as refused:
        _submissions(unconfigured_client, variables).rerun_report(
            _rerun(variables=("snap", "snep"))
        )

    assert refused.value.unknown_variables == ("snep",)


def test_a_rerun_without_a_list_checks_no_variables() -> None:
    client = RecordingRerunService(StartedReportRun(report_run_id=REPORT_ID))
    variables = RunningCatalogVariables()

    _submissions(lambda: client, variables).rerun_report(_rerun(variables=None))

    assert variables.checked == []
    assert len(client.reruns) == 1


def test_a_household_reports_rerun_passes_on_the_variables_it_lists(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    with sessions() as session:
        stored = store_household_report(session, run=succeeded_run())
    assert stored.report_run_id is not None
    client = RecordingRerunService(StartedReportRun(report_run_id=stored.report_run_id))
    reports = V2StoredReportService(
        StoredReportDatabaseSession(sessions),
        current_versions=current_versions,
        submissions=client,
    )

    reports.rerun_report(
        country_id="us",
        report_id=stored.report_id,
        force=False,
        variables=["snap", "household_net_income"],
    )
    reports.rerun_report(country_id="us", report_id=stored.report_id, force=False)

    assert [rerun.variables for rerun in client.reruns] == [
        ("snap", "household_net_income"),
        None,
    ]


def test_a_rerun_listing_variables_of_an_economy_report_is_refused_unsent(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    # Imported here because the change these tests precede adds it.
    from policyengine_api.services.v2.stored_reports.validators import (
        VariablesNotAvailableError,
    )

    with sessions() as session:
        report_id = store_economy_report(session)
    client = RecordingRerunService(StartedReportRun(report_run_id=REPORT_ID))
    reports = V2StoredReportService(
        StoredReportDatabaseSession(sessions),
        current_versions=current_versions,
        submissions=client,
    )

    with pytest.raises(VariablesNotAvailableError) as refused:
        reports.rerun_report(
            country_id="us", report_id=report_id, force=False, variables=["snap"]
        )

    assert str(refused.value) == (
        "Only a household report lists the variables to calculate; this report "
        "is an economy report"
    )
    assert client.reruns == []


def test_a_household_report_passes_on_the_variables_it_lists() -> None:
    service = FakeReportService(report=household_report_read())

    response = report_route_client(reports=service).post(
        REPORTS, json=household_body(variables=SUMMARY_VARIABLES)
    )

    assert response.status_code == 201, response.text
    ((name, arguments),) = service.calls
    assert name == "create_report"
    assert arguments["report_input"].variables == SUMMARY_VARIABLES


def test_a_household_report_of_the_longest_list_is_accepted() -> None:
    service = FakeReportService(report=household_report_read())

    response = report_route_client(reports=service).post(
        REPORTS, json=household_body(variables=LONGEST_LIST)
    )

    assert response.status_code == 201, response.text
    ((_, arguments),) = service.calls
    assert arguments["report_input"].variables == LONGEST_LIST


def test_a_report_body_over_1_mib_is_refused() -> None:
    service = FakeReportService(report=household_report_read())

    response = report_route_client(reports=service).post(
        REPORTS, json=household_body(padding="x" * ONE_MEBIBYTE)
    )

    assert response.status_code == 413
    assert service.calls == []


def test_a_household_report_listing_unknown_variables_answers_422_naming_them() -> None:
    service = FakeReportService(
        error=HouseholdCalculationVariablesUnknownError(("removed_benefit", "snep"))
    )

    response = report_route_client(reports=service).post(
        REPORTS, json=household_body(variables=["snap", "snep", "removed_benefit"])
    )

    assert response.status_code == 422
    assert response.json() == UNKNOWN_VARIABLES_ANSWER


def test_running_a_household_report_again_passes_on_its_variables() -> None:
    service = FakeReportRunService(report=household_report_read())

    response = report_route_client(reports=service).post(
        RUNS, json={"variables": SUMMARY_VARIABLES}
    )

    assert response.status_code == 201, response.text
    assert service.calls == [
        (
            "rerun_report",
            {
                "country_id": "us",
                "report_id": REPORT_ID,
                "force": False,
                "include_cliffs": False,
                "variables": SUMMARY_VARIABLES,
            },
        )
    ]


def test_a_rerun_of_the_longest_list_is_accepted() -> None:
    service = FakeReportRunService(report=household_report_read())

    response = report_route_client(reports=service).post(
        RUNS, json={"variables": LONGEST_LIST}
    )

    assert response.status_code == 201, response.text
    ((_, arguments),) = service.calls
    assert arguments["variables"] == LONGEST_LIST


def test_a_rerun_listing_unknown_variables_answers_422_naming_them() -> None:
    service = FakeReportRunService(
        error=HouseholdCalculationVariablesUnknownError(("removed_benefit", "snep"))
    )

    response = report_route_client(reports=service).post(
        RUNS, json={"variables": ["snap", "snep", "removed_benefit"]}
    )

    assert response.status_code == 422
    assert response.json() == UNKNOWN_VARIABLES_ANSWER


def test_a_rerun_listing_variables_of_a_report_that_takes_none_answers_422() -> None:
    # Imported here because the change these tests precede adds it.
    from policyengine_api.services.v2.stored_reports.validators import (
        VariablesNotAvailableError,
    )

    service = FakeReportRunService(error=VariablesNotAvailableError("budget_window"))

    response = report_route_client(reports=service).post(
        RUNS, json={"variables": ["snap"]}
    )

    assert response.status_code == 422
    assert response.json() == {
        "status": "error",
        "message": (
            "Only a household report lists the variables to calculate; this "
            "report is a budget window"
        ),
    }


def test_the_openapi_document_describes_the_list_its_limit_and_its_refusal() -> None:
    document = report_route_client().get("/v2/openapi.json").json()
    schemas = document["components"]["schemas"]
    create = document["paths"]["/v2/reports"]["post"]["responses"]
    rerun = document["paths"]["/v2/reports/{report_id}/runs"]["post"]["responses"]

    for schema_name in ("HouseholdReportCreateRequest", "ReportRerunRequest"):
        listed = schemas[schema_name]["properties"]["variables"]
        (array,) = [option for option in listed["anyOf"] if option["type"] == "array"]
        assert (array["minItems"], array["maxItems"]) == (1, MAXIMUM_LISTED_VARIABLES)
        assert array["items"]["maxLength"] == MAXIMUM_VARIABLE_NAME_LENGTH
    for responses in (create, rerun):
        assert responses["413"]["description"] == "The request body exceeds 1 MiB."
        refusals = responses["422"]["content"]["application/json"]["schema"]
        assert {"$ref": "#/components/schemas/V2UnknownVariablesErrorResponse"} in (
            refusals["anyOf"]
        )
        assert "unknown_variables" in responses["422"]["description"]
