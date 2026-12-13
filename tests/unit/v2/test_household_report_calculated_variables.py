"""A household report's read names the variables each side's run calculated.

A household report's request may list the variables its runs calculate. The
simulation service records each list, sorted, in ``household_run_variables``
for each side's simulation run; a run with no row calculated every variable,
as every run did before lists existed. Reading a household report gives
``calculated_variables``: each side's list, null for a side that calculated
every variable, and null as a whole for a report with no run. App v3
compares it with the variables its views read and asks for any others as an
extra calculation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from policyengine_api.data.v2.models import (
    HouseholdRunVariables,
    ReportRunStatus,
)
from tests.unit.v2.stored_report_support import (
    REPORT_ID,
    FakeReportService,
    report_route_client,
)
from tests.unit.v2.test_household_report_reads import (
    RunToStore,
    reports,  # noqa: F401  # the fixture the service tests use
    sessions,  # noqa: F401  # the fixture the service tests use
    store_household_report,
    succeeded_run,
)
from tests.unit.v2.test_household_report_routes import household_report_read

if TYPE_CHECKING:
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from policyengine_api.services.v2.stored_reports.services import (
        V2StoredReportService,
    )
    from tests.unit.v2.test_household_report_reads import StoredHouseholdReport

SUMMARY_VARIABLES = ["employment_income", "household_net_income", "snap"]
REFORM_VARIABLES = ["household_net_income", "snap"]


def _record_variables(
    session: Session, stored: StoredHouseholdReport, *, side: str, variables: list[str]
) -> None:
    """Record the variables one side's run calculated, as the service records them."""
    run_id = stored.baseline_run_id if side == "baseline" else stored.reform_run_id
    simulation_id = (
        stored.baseline_simulation_id
        if side == "baseline"
        else stored.reform_simulation_id
    )
    assert run_id is not None
    assert simulation_id is not None
    session.add(
        HouseholdRunVariables(
            simulation_run_id=run_id, simulation_id=simulation_id, variables=variables
        )
    )
    session.commit()


def _calculated_variables(read: object) -> Any:
    calculated = getattr(read, "calculated_variables", "absent")
    if calculated is None or calculated == "absent":
        return calculated
    return {"baseline": calculated.baseline, "reform": calculated.reform}


def test_a_household_report_reads_each_sides_listed_variables(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
    reports: V2StoredReportService,  # noqa: F811  # the fixture imported above
) -> None:
    with sessions() as session:
        stored = store_household_report(session, run=succeeded_run())
        _record_variables(session, stored, side="baseline", variables=SUMMARY_VARIABLES)
        _record_variables(session, stored, side="reform", variables=REFORM_VARIABLES)

    read = reports.get_report(country_id="us", report_id=stored.report_id)

    assert _calculated_variables(read) == {
        "baseline": tuple(SUMMARY_VARIABLES),
        "reform": tuple(REFORM_VARIABLES),
    }


def test_a_side_whose_run_lists_no_variables_calculated_every_variable(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
    reports: V2StoredReportService,  # noqa: F811  # the fixture imported above
) -> None:
    with sessions() as session:
        stored = store_household_report(session, run=succeeded_run())
        _record_variables(session, stored, side="baseline", variables=SUMMARY_VARIABLES)

    read = reports.get_report(country_id="us", report_id=stored.report_id)

    assert _calculated_variables(read) == {
        "baseline": tuple(SUMMARY_VARIABLES),
        "reform": None,
    }


def test_a_report_stored_before_lists_existed_calculated_every_variable(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
    reports: V2StoredReportService,  # noqa: F811  # the fixture imported above
) -> None:
    with sessions() as session:
        stored = store_household_report(session, run=succeeded_run())

    read = reports.get_report(country_id="us", report_id=stored.report_id)

    assert _calculated_variables(read) == {"baseline": None, "reform": None}


def test_a_report_of_the_baseline_alone_has_no_reform_variables(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
    reports: V2StoredReportService,  # noqa: F811  # the fixture imported above
) -> None:
    with sessions() as session:
        stored = store_household_report(
            session, with_reform=False, run=succeeded_run(reform_result=None)
        )
        _record_variables(session, stored, side="baseline", variables=SUMMARY_VARIABLES)

    read = reports.get_report(country_id="us", report_id=stored.report_id)

    assert _calculated_variables(read) == {
        "baseline": tuple(SUMMARY_VARIABLES),
        "reform": None,
    }


def test_an_unfinished_run_names_the_variables_it_will_calculate(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
    reports: V2StoredReportService,  # noqa: F811  # the fixture imported above
) -> None:
    with sessions() as session:
        stored = store_household_report(
            session, run=RunToStore(status=ReportRunStatus.RUNNING)
        )
        _record_variables(session, stored, side="baseline", variables=SUMMARY_VARIABLES)
        _record_variables(session, stored, side="reform", variables=REFORM_VARIABLES)

    read = reports.get_report(country_id="us", report_id=stored.report_id)

    assert _calculated_variables(read) == {
        "baseline": tuple(SUMMARY_VARIABLES),
        "reform": tuple(REFORM_VARIABLES),
    }


def test_a_report_with_no_run_names_no_calculated_variables(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
    reports: V2StoredReportService,  # noqa: F811  # the fixture imported above
) -> None:
    with sessions() as session:
        stored = store_household_report(session, run=None)

    read = reports.get_report(country_id="us", report_id=stored.report_id)

    assert _calculated_variables(read) is None


def _calculated(baseline: list[str] | None, reform: list[str] | None) -> Any:
    # Imported here because the change these tests precede adds it.
    from policyengine_api.services.v2.stored_reports.household_results.types import (
        CalculatedVariables,
    )

    return CalculatedVariables(
        baseline=None if baseline is None else tuple(baseline),
        reform=None if reform is None else tuple(reform),
    )


def _read_item(**changes: Any) -> dict[str, Any]:
    service = FakeReportService(report=household_report_read(**changes))
    response = report_route_client(reports=service).get(
        f"/v2/reports/{REPORT_ID}?country_id=us"
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]["item"]


def test_the_report_read_answers_each_sides_calculated_variables() -> None:
    item = _read_item(
        calculated_variables=_calculated(SUMMARY_VARIABLES, REFORM_VARIABLES)
    )

    assert item.get("calculated_variables", "absent") == {
        "baseline": SUMMARY_VARIABLES,
        "reform": REFORM_VARIABLES,
    }


def test_a_side_that_calculated_every_variable_answers_null() -> None:
    item = _read_item(calculated_variables=_calculated(None, REFORM_VARIABLES))

    assert item.get("calculated_variables", "absent") == {
        "baseline": None,
        "reform": REFORM_VARIABLES,
    }


def test_a_report_with_no_run_answers_null_calculated_variables() -> None:
    item = _read_item(calculated_variables=None, run=None, status="pending")

    assert item.get("calculated_variables", "absent") is None


def test_the_openapi_document_describes_the_calculated_variables() -> None:
    document = report_route_client().get("/v2/openapi.json").json()
    schemas = document["components"]["schemas"]

    item = schemas["HouseholdReportItem"]
    assert "calculated_variables" in item.get("required", [])
    options = item["properties"]["calculated_variables"]["anyOf"]
    (reference,) = [option["$ref"] for option in options if "$ref" in option]
    sides = schemas[reference.rsplit("/", 1)[-1]]
    assert set(sides["properties"]) == {"baseline", "reform"}
    assert set(sides["required"]) == {"baseline", "reform"}
    for side in ("baseline", "reform"):
        (listed,) = [
            option
            for option in sides["properties"][side]["anyOf"]
            if option.get("type") == "array"
        ]
        assert listed["items"]["type"] == "string"
