"""Check household reports before the simulation service creates them."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from policyengine_api.data.v2.catalog.catalog_selection_validation import (
    MetadataCatalogUnavailableError,
)
from policyengine_api.services.v2.countries.types import CountryRead
from policyengine_api.services.v2.dynamics.validators import (
    DynamicNotFoundError,
    DynamicParametersMissingError,
    DynamicStorageError,
)
from policyengine_api.services.v2.household_calculations.validators import (
    HouseholdCalculationCountryError,
    HouseholdCalculationInputError,
    HouseholdCalculationYearError,
)
from policyengine_api.services.v2.households.types import HouseholdRead
from policyengine_api.services.v2.households.validators import (
    HouseholdNotFoundError,
)
from policyengine_api.services.v2.policies.validators import (
    PolicyNotFoundError,
    PolicyParametersMissingError,
)
from policyengine_api.services.v2.simulation_service.services import (
    SimulationSubmissionService,
)
from policyengine_api.services.v2.simulation_service.types import (
    HouseholdReportCreationInput,
    SubmittedReport,
)
from policyengine_api.services.v2.simulation_service.validators import (
    SubmissionStorageError,
)
from tests.unit.v2.test_simulation_submissions import (
    HOUSEHOLD_ONLY_UK,
    OTHER_POLICY_ID,
    OUTDATED_DYNAMIC_ID,
    OUTDATED_POLICY_ID,
    REMOVED_ASSUMPTIONS,
    REMOVED_PARAMETERS,
    SECOND_OUTDATED_POLICY_ID,
    SERVED_COUNTRIES,
    STORED_DYNAMIC_ID,
    STORED_POLICY_ID,
    UK_DYNAMIC_ID,
    StoredCountries,
    StoredDynamics,
    StoredPolicies,
)

HOUSEHOLD_ID = UUID("00000000-0000-0000-0000-00000000d001")
OTHER_HOUSEHOLD_ID = UUID("00000000-0000-0000-0000-00000000d002")
# A stored household with no default year, which no report can calculate.
UNDATED_HOUSEHOLD_ID = UUID("00000000-0000-0000-0000-00000000d003")
STORED_AT = datetime(2026, 11, 13, tzinfo=UTC)
# A country whose countries row offers economy reports but no household
# calculations.
ECONOMY_ONLY_US = [
    CountryRead(id="uk", household_enabled=True, society_wide_enabled=True),
    CountryRead(id="us", household_enabled=False, society_wide_enabled=True),
]


@dataclass
class StoredHouseholds:
    """HOUSEHOLD_ID and UNDATED_HOUSEHOLD_ID, stored in every country.

    Any other household is not stored. UNDATED_HOUSEHOLD_ID has no default
    year.

    With ``error``, every read raises it, as a database that cannot be read
    does.
    """

    error: Exception | None = None
    age: object = 40
    asked: list[tuple[str, UUID]] = field(default_factory=list)

    def get_household(self, *, country_id: str, household_id: UUID) -> HouseholdRead:
        self.asked.append((country_id, household_id))
        if self.error is not None:
            raise self.error
        if household_id not in {HOUSEHOLD_ID, UNDATED_HOUSEHOLD_ID}:
            msg = f"Household {household_id} was not found"
            raise HouseholdNotFoundError(msg)
        return HouseholdRead(
            id=household_id,
            country_id=country_id,
            default_year=None if household_id == UNDATED_HOUSEHOLD_ID else 2026,
            household_data={
                "people": [{"id": "person-1", "values": {"age": {"2026": self.age}}}]
            },
            created_at=STORED_AT,
            updated_at=STORED_AT,
        )


@dataclass
class RecordingHouseholdReportService:
    """The simulation service's client, recording the household reports it is sent."""

    household_reports: list[HouseholdReportCreationInput] = field(default_factory=list)

    def submit_household_report(
        self, report: HouseholdReportCreationInput
    ) -> SubmittedReport:
        self.household_reports.append(report)
        return SubmittedReport(report_id=uuid4(), report_run_id=uuid4())


def unconfigured_client() -> RecordingHouseholdReportService:
    msg = "the simulation service must not be asked"
    raise AssertionError(msg)


def household_report_input(**changes: Any) -> HouseholdReportCreationInput:
    values: dict[str, Any] = {
        "country_id": "us",
        "kind": "household",
        "label": "My household under the reform",
        "household_id": str(HOUSEHOLD_ID),
        "baseline": {},
        "reform": {"policy_id": str(STORED_POLICY_ID)},
    }
    return HouseholdReportCreationInput.model_validate({**values, **changes})


def household_submissions(
    client_factory: Any,
    *,
    countries: list[CountryRead] = SERVED_COUNTRIES,
    households: StoredHouseholds | None = None,
    policies: StoredPolicies | None = None,
    dynamics: StoredDynamics | None = None,
) -> SimulationSubmissionService:
    return SimulationSubmissionService(
        countries=StoredCountries(countries=countries),
        households=households or StoredHouseholds(),
        policies=policies or StoredPolicies(),
        dynamics=dynamics or StoredDynamics(),
        client_factory=client_factory,
    )


def test_a_household_report_is_sent_once_its_country_household_and_policies_pass() -> (
    None
):
    client = RecordingHouseholdReportService()
    households = StoredHouseholds()
    policies = StoredPolicies()
    report = household_report_input(baseline={"policy_id": str(STORED_POLICY_ID)})

    submitted = household_submissions(
        lambda: client, households=households, policies=policies
    ).submit_household_report(report)

    assert client.household_reports == [report]
    assert isinstance(submitted, SubmittedReport)
    assert households.asked == [("us", HOUSEHOLD_ID)]
    assert policies.asked == [("us", STORED_POLICY_ID)]


def test_a_household_only_country_can_submit_household_reports() -> None:
    client = RecordingHouseholdReportService()
    report = household_report_input(country_id="uk")

    household_submissions(
        lambda: client, countries=HOUSEHOLD_ONLY_UK
    ).submit_household_report(report)

    assert client.household_reports == [report]


@pytest.mark.parametrize(
    "countries",
    [
        pytest.param(ECONOMY_ONLY_US, id="household-calculations-off"),
        pytest.param(SERVED_COUNTRIES[:1], id="no-countries-row"),
    ],
)
def test_a_country_without_household_calculations_is_refused_before_anything_is_read(
    countries: list[CountryRead],
) -> None:
    households = StoredHouseholds()
    policies = StoredPolicies()
    service = household_submissions(
        unconfigured_client,
        countries=countries,
        households=households,
        policies=policies,
    )

    with pytest.raises(HouseholdCalculationCountryError, match="country us"):
        service.submit_household_report(household_report_input())
    assert households.asked == []
    assert policies.asked == []


def test_a_household_not_stored_in_the_country_is_refused_before_the_policies() -> None:
    policies = StoredPolicies()
    service = household_submissions(unconfigured_client, policies=policies)

    with pytest.raises(HouseholdNotFoundError, match=str(OTHER_HOUSEHOLD_ID)):
        service.submit_household_report(
            household_report_input(household_id=str(OTHER_HOUSEHOLD_ID))
        )
    assert policies.asked == []


def test_a_household_with_no_default_year_is_refused_before_the_policies() -> None:
    policies = StoredPolicies()
    service = household_submissions(unconfigured_client, policies=policies)

    with pytest.raises(HouseholdCalculationYearError):
        service.submit_household_report(
            household_report_input(
                household_id=str(UNDATED_HOUSEHOLD_ID),
                reform={"policy_id": str(OTHER_POLICY_ID)},
            )
        )
    assert policies.asked == []


@pytest.mark.parametrize("side", ["baseline", "reform"])
def test_a_household_report_naming_a_policy_not_stored_in_the_country_is_refused(
    side: str,
) -> None:
    service = household_submissions(unconfigured_client)

    with pytest.raises(PolicyNotFoundError, match=str(OTHER_POLICY_ID)):
        service.submit_household_report(
            household_report_input(**{side: {"policy_id": str(OTHER_POLICY_ID)}})
        )


def test_the_baselines_policy_with_missing_parameters_is_refused_first() -> None:
    service = household_submissions(unconfigured_client)

    with pytest.raises(PolicyParametersMissingError) as refused:
        service.submit_household_report(
            household_report_input(
                baseline={"policy_id": str(OUTDATED_POLICY_ID)},
                reform={"policy_id": str(SECOND_OUTDATED_POLICY_ID)},
            )
        )

    assert refused.value.policy_id == OUTDATED_POLICY_ID
    assert refused.value.missing_parameters == REMOVED_PARAMETERS


def test_a_policy_not_stored_comes_before_one_with_missing_parameters() -> None:
    service = household_submissions(unconfigured_client)

    with pytest.raises(PolicyNotFoundError):
        service.submit_household_report(
            household_report_input(
                baseline={"policy_id": str(OUTDATED_POLICY_ID)},
                reform={"policy_id": str(OTHER_POLICY_ID)},
            )
        )


def test_a_report_of_the_baseline_alone_checks_only_the_baselines_policy() -> None:
    client = RecordingHouseholdReportService()
    policies = StoredPolicies()
    report = household_report_input(
        baseline={"policy_id": str(STORED_POLICY_ID)}, reform=None
    )

    household_submissions(lambda: client, policies=policies).submit_household_report(
        report
    )

    assert policies.asked == [("us", STORED_POLICY_ID)]
    assert client.household_reports[0].reform is None


def test_each_sides_dynamic_is_checked_in_the_country_and_sent() -> None:
    client = RecordingHouseholdReportService()
    dynamics = StoredDynamics()
    report = household_report_input(
        baseline={"dynamic_id": str(STORED_DYNAMIC_ID)},
        reform={
            "policy_id": str(STORED_POLICY_ID),
            "dynamic_id": str(STORED_DYNAMIC_ID),
        },
    )

    household_submissions(lambda: client, dynamics=dynamics).submit_household_report(
        report
    )

    assert client.household_reports == [report]
    assert client.household_reports[0].baseline.dynamic_id == STORED_DYNAMIC_ID
    assert client.household_reports[0].reform is not None
    assert client.household_reports[0].reform.dynamic_id == STORED_DYNAMIC_ID
    # The one dynamic both sides name is read once.
    assert dynamics.asked == [("us", STORED_DYNAMIC_ID)]


@pytest.mark.parametrize("side", ["baseline", "reform"])
def test_one_side_may_name_a_dynamic_the_other_does_not(side: str) -> None:
    # As for an economy report, each side keeps its own dynamic, and nothing
    # requires the two to match.
    client = RecordingHouseholdReportService()
    dynamics = StoredDynamics()
    report = household_report_input(**{side: {"dynamic_id": str(STORED_DYNAMIC_ID)}})

    household_submissions(lambda: client, dynamics=dynamics).submit_household_report(
        report
    )

    assert client.household_reports == [report]
    assert dynamics.asked == [("us", STORED_DYNAMIC_ID)]


def test_a_household_report_without_dynamics_reads_none() -> None:
    dynamics = StoredDynamics()
    client = RecordingHouseholdReportService()

    household_submissions(lambda: client, dynamics=dynamics).submit_household_report(
        household_report_input()
    )

    assert dynamics.asked == []


@pytest.mark.parametrize("side", ["baseline", "reform"])
def test_a_sides_dynamic_of_another_country_is_not_found(side: str) -> None:
    service = household_submissions(unconfigured_client)

    with pytest.raises(DynamicNotFoundError, match=str(UK_DYNAMIC_ID)):
        service.submit_household_report(
            household_report_input(**{side: {"dynamic_id": str(UK_DYNAMIC_ID)}})
        )


def test_a_uk_household_report_takes_a_uk_dynamic() -> None:
    client = RecordingHouseholdReportService()
    dynamics = StoredDynamics()
    report = household_report_input(
        country_id="uk", baseline={"dynamic_id": str(UK_DYNAMIC_ID)}, reform=None
    )

    household_submissions(
        lambda: client, countries=HOUSEHOLD_ONLY_UK, dynamics=dynamics
    ).submit_household_report(report)

    assert client.household_reports == [report]
    assert dynamics.asked == [("uk", UK_DYNAMIC_ID)]


def test_a_sides_dynamic_setting_parameters_the_catalog_lacks_is_refused() -> None:
    service = household_submissions(unconfigured_client)

    with pytest.raises(DynamicParametersMissingError) as refused:
        service.submit_household_report(
            household_report_input(
                reform={
                    "policy_id": str(STORED_POLICY_ID),
                    "dynamic_id": str(OUTDATED_DYNAMIC_ID),
                }
            )
        )

    assert isinstance(refused.value, PolicyParametersMissingError)
    assert refused.value.dynamic_id == OUTDATED_DYNAMIC_ID
    assert refused.value.missing_parameters == REMOVED_ASSUMPTIONS


def test_a_household_reports_policies_are_checked_before_its_dynamics() -> None:
    dynamics = StoredDynamics()
    service = household_submissions(unconfigured_client, dynamics=dynamics)

    with pytest.raises(PolicyNotFoundError):
        service.submit_household_report(
            household_report_input(
                baseline={"dynamic_id": str(UK_DYNAMIC_ID)},
                reform={"policy_id": str(OTHER_POLICY_ID)},
            )
        )

    assert dynamics.asked == []


def test_a_report_of_the_baseline_alone_checks_only_the_baselines_dynamic() -> None:
    client = RecordingHouseholdReportService()
    dynamics = StoredDynamics()
    report = household_report_input(
        baseline={"dynamic_id": str(STORED_DYNAMIC_ID)}, reform=None
    )

    household_submissions(lambda: client, dynamics=dynamics).submit_household_report(
        report
    )

    assert dynamics.asked == [("us", STORED_DYNAMIC_ID)]


@pytest.mark.parametrize(
    "error",
    [
        DynamicStorageError("dynamics cannot be read"),
        OperationalError("SELECT dynamics", {}, Exception("connection refused")),
        MetadataCatalogUnavailableError("catalog cannot be queried"),
    ],
)
def test_a_household_reports_dynamic_read_that_fails_is_a_storage_failure(
    error: Exception,
) -> None:
    service = household_submissions(
        unconfigured_client, dynamics=StoredDynamics(error=error)
    )

    with pytest.raises(SubmissionStorageError) as failure:
        service.submit_household_report(
            household_report_input(baseline={"dynamic_id": str(STORED_DYNAMIC_ID)})
        )

    assert failure.value.__cause__ is error


@pytest.mark.parametrize(
    ("households", "policies"),
    [
        pytest.param(
            StoredHouseholds(error=OperationalError("SELECT", {}, Exception())),
            StoredPolicies(),
            id="households-unreadable",
        ),
        pytest.param(
            StoredHouseholds(),
            StoredPolicies(error=OperationalError("SELECT", {}, Exception())),
            id="policies-unreadable",
        ),
        pytest.param(
            StoredHouseholds(),
            StoredPolicies(error=MetadataCatalogUnavailableError("no catalog")),
            id="catalog-unreadable",
        ),
    ],
)
def test_storage_that_cannot_be_read_while_checking_is_a_storage_failure(
    households: StoredHouseholds, policies: StoredPolicies
) -> None:
    service = household_submissions(
        unconfigured_client, households=households, policies=policies
    )

    with pytest.raises(SubmissionStorageError):
        service.submit_household_report(household_report_input())


def test_a_household_report_without_a_reform_is_of_the_baseline_alone() -> None:
    report = HouseholdReportCreationInput.model_validate(
        {
            "country_id": "us",
            "kind": "household",
            "label": "My household",
            "household_id": str(HOUSEHOLD_ID),
            "baseline": {},
        }
    )

    assert report.reform is None
    assert report.description is None


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"label": ""}, id="empty-label"),
        # The report is for the household's default year, so it names none.
        pytest.param({"year": 2026}, id="year"),
        # A household report always adds every variable the household lacks.
        pytest.param({"add_missing_variables": True}, id="add-missing-variables"),
        pytest.param(
            {"baseline": {"dynamic_id": "not-a-uuid"}}, id="dynamic-not-a-uuid"
        ),
        pytest.param({"region_code": "us"}, id="region"),
        pytest.param({"household_id": "not-a-uuid"}, id="household-not-a-uuid"),
        pytest.param({"kind": "economy"}, id="another-kind"),
    ],
)
def test_a_household_report_outside_its_schema_is_refused(
    changes: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        household_report_input(**changes)


@pytest.mark.parametrize("missing", ["household_id", "baseline"])
def test_a_household_report_needs_its_household_and_baseline(
    missing: str,
) -> None:
    values: dict[str, Any] = {
        "country_id": "us",
        "kind": "household",
        "label": "My household",
        "household_id": str(HOUSEHOLD_ID),
        "baseline": {},
    }
    del values[missing]

    with pytest.raises(ValidationError):
        HouseholdReportCreationInput.model_validate(values)


def test_a_report_of_a_household_with_text_for_a_number_is_refused() -> None:
    households = StoredHouseholds(age="abc")

    with pytest.raises(HouseholdCalculationInputError, match="must be a number"):
        household_submissions(
            unconfigured_client, households=households
        ).submit_household_report(household_report_input())
