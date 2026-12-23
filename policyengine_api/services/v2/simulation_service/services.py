"""Check simulations and reports, then ask the simulation service to create them.

Every submission to the simulation service's ``POST /simulations`` and
``POST /reports`` (economy reports, budget windows and household reports) goes
through ``SimulationSubmissionService``, so checks that apply to all of them
live in one place. It checks, in order, that the
country's ``countries`` row allows economy calculations (a household-only
country does not), that each policy the submission names is stored in the
country, through the same service as ``/v2/policies`` (current law names
none), and that none of those policies sets a parameter the running catalog
version lacks (``require_runnable_policies``, which re-runs call too). Each
dynamic the submission names is then checked the same way, through the same
service as ``/v2/dynamics`` (none means no assumptions beyond the model's
defaults): ``require_runnable_dynamics``, which household calculations call
too. Only then is the simulation service asked. The submission's region is
checked by the simulation service, which reads it, and the region's dataset,
in the catalog version of API v1's installed PolicyEngine.py version.

A household report is checked the same way, except that its country's row
must allow household calculations instead (a household-only country passes),
and the household it names must be stored in the country, through the same
service as ``/v2/households``, with a default year, which the report
calculates, and no number given as text that isn't one; the household is checked
before the policies, and the policies before the dynamics. Last, every
variable the report lists must be a variable of the running catalog version,
unless that version has no published catalog for the country. These are the
checks
``/v2/household-calculations`` makes, with the same errors.

Running a stored report again (``POST /reports/{report_id}/runs``) checks
its country as a new report of its kind is checked, then the policies its
simulations name, then the variables a household report's re-run lists.
Its dynamics are not checked again: each was checked to be the country's
when the report was created, and the simulation service refuses a re-run
whose dynamic sets parameters its catalog version lacks.

Asking for extra calculations of a household report's run (``POST
/reports/{report_id}/runs/{report_run_id}/household-calculations``) checks
that the country's row allows household calculations, then that every
variable listed is a variable of the running catalog version, as a household
report's are checked. The run's policies and dynamics are not checked
again: the simulation service calculates only a run on the versions API v1 is
deployed with, and refuses one whose stored household or policies it cannot
calculate.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

from sqlalchemy.exc import SQLAlchemyError

from policyengine_api.data.v2.catalog.catalog_selection_validation import (
    MetadataCatalogUnavailableError,
)
from policyengine_api.services.v2.dynamics.validators import (
    DynamicStorageError,
    require_dynamic_parameters_present,
)
from policyengine_api.services.v2.household_calculations.validators import (
    HouseholdCalculationStorageError,
    require_default_year,
    require_household_country,
    require_stored_number_inputs,
)
from policyengine_api.services.v2.policies.validators import (
    require_policy_parameters_present,
)
from policyengine_api.services.v2.simulation_service.validators import (
    SubmissionStorageError,
    require_economy_country,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence
    from uuid import UUID

    from policyengine_core.taxbenefitsystems import (  # type: ignore[import-untyped]  # policyengine_core ships no type information
        TaxBenefitSystem,
    )

    from policyengine_api.services.v2.countries.types import CountryRead
    from policyengine_api.services.v2.household_calculations.types import (
        HouseholdSource,
    )
    from policyengine_api.services.v2.simulation_service.types import (
        BudgetWindowReportCreationInput,
        CountrySource,
        CreatedHouseholdRunCalculations,
        DynamicSource,
        EconomyReportCreationInput,
        EconomySimulationCreationInput,
        HouseholdReportCreationInput,
        HouseholdRunCalculationsInput,
        PolicySource,
        ReportRerunInput,
        ReportRerunKind,
        SimulationServiceClient,
        StartedReportRun,
        SubmittedBudgetWindow,
        SubmittedReport,
        SubmittedSimulation,
        VariableSource,
    )

    # A check of a country's row, raising unless it allows a kind of calculation.
    CountryCheck = Callable[[Iterable[CountryRead], str], None]


@contextmanager
def _storage_failures() -> Iterator[None]:
    """Raise SubmissionStorageError for a read that failed.

    That includes the policy and dynamic checks' catalog query, which their
    services report as MetadataCatalogUnavailableError, the dynamic
    service's DynamicStorageError, and the variable check's
    HouseholdCalculationStorageError.
    """
    try:
        yield
    except (
        SQLAlchemyError,
        MetadataCatalogUnavailableError,
        DynamicStorageError,
        HouseholdCalculationStorageError,
    ) as error:
        msg = "V2 storage is unavailable to check the submission"
        raise SubmissionStorageError(msg) from error


def installed_country_model(country_id: str) -> TaxBenefitSystem:
    """Return the installed model, which a household's values must suit."""
    from policyengine_api.country import (  # noqa: PLC0415  # importing country loads every country model; only a submission needs one here
        COUNTRIES,
    )

    return COUNTRIES[country_id].tax_benefit_system


def require_runnable_policies(
    policies: PolicySource, *, country_id: str, policy_ids: Iterable[UUID | None]
) -> None:
    """Raise unless each named policy is stored and its parameters all exist.

    Every policy is read before any is checked, so PolicyNotFoundError for a
    policy the country does not store comes before PolicyParametersMissingError
    for one that sets parameters the running catalog version lacks; the
    latter names the first such policy in ``policy_ids``. Current law (None)
    names no policy, and a policy the running catalog could not check passes.
    Raise SubmissionStorageError when the database or its catalog cannot be
    read. Anything else that starts a run of stored policies, such as a re-run,
    checks them here first.
    """
    with _storage_failures():
        stored_policies = [
            policies.get_policy(country_id=country_id, policy_id=policy_id)
            for policy_id in dict.fromkeys(policy_ids)
            if policy_id is not None
        ]
    for policy in stored_policies:
        require_policy_parameters_present(policy.id, policy.missing_parameters)


def require_runnable_dynamics(
    dynamics: DynamicSource, *, country_id: str, dynamic_ids: Iterable[UUID | None]
) -> None:
    """Raise unless each named dynamic is the country's and its parameters all exist.

    As for policies, every dynamic is read before any is checked, so
    DynamicNotFoundError for a dynamic the country does not store comes
    before DynamicParametersMissingError for one that sets parameters the
    running catalog version lacks. None names no dynamic, and a dynamic the
    running catalog could not check passes. Raise SubmissionStorageError when
    the database or its catalog cannot be read.
    """
    with _storage_failures():
        stored_dynamics = [
            dynamics.get_dynamic(country_id=country_id, dynamic_id=dynamic_id)
            for dynamic_id in dict.fromkeys(dynamic_ids)
            if dynamic_id is not None
        ]
    for dynamic in stored_dynamics:
        require_dynamic_parameters_present(dynamic.id, dynamic.missing_parameters)


class SimulationSubmissionService:
    """Check submissions, then send them to the simulation service."""

    def __init__(  # noqa: PLR0913  # each source a check reads, then the client
        self,
        *,
        countries: CountrySource,
        households: HouseholdSource,
        policies: PolicySource,
        dynamics: DynamicSource,
        client_factory: Callable[[], SimulationServiceClient],
        variables: VariableSource | None = None,
    ) -> None:
        """Check through these sources; send through ``client_factory``'s client.

        ``households`` is read only for a household report, ``dynamics``
        only for a submission that names a dynamic, and ``variables`` only
        for a household report or re-run that lists variables; without
        ``variables`` the names a list holds are sent unchecked. The client
        is built only once a submission passes the checks, so a refused
        submission gets its own answer even when the simulation service is
        not configured.
        """
        self._countries = countries
        self._households = households
        self._policies = policies
        self._dynamics = dynamics
        self._variables = variables
        self._client_factory = client_factory

    def _require_known_variables(
        self, country_id: str, variables: Sequence[str] | None
    ) -> None:
        """Raise for listed names the running catalog version doesn't have.

        Raise HouseholdCalculationVariablesUnknownError naming them, and
        SubmissionStorageError when the catalog cannot be read. Nothing is
        read for no list, or without a variable source.
        """
        if variables is None or self._variables is None:
            return
        with _storage_failures():
            self._variables.require_known_variables(
                country_id=country_id, variables=variables
            )

    def _check(
        self,
        country_id: str,
        policy_ids: Iterable[UUID | None],
        dynamic_ids: Iterable[UUID | None] = (),
        *,
        require_country: CountryCheck = require_economy_country,
    ) -> None:
        """Raise unless the country passes ``require_country`` and all can run.

        By default the country must have economy calculations. Raise the
        country check's error (EconomyCalculationsUnsupportedError by
        default), then PolicyNotFoundError, then PolicyParametersMissingError,
        then DynamicNotFoundError, then DynamicParametersMissingError, and
        SubmissionStorageError when the database or its catalog cannot be
        read.
        """
        with _storage_failures():
            require_country(self._countries.list_countries(), country_id)
        require_runnable_policies(
            self._policies, country_id=country_id, policy_ids=policy_ids
        )
        require_runnable_dynamics(
            self._dynamics, country_id=country_id, dynamic_ids=dynamic_ids
        )

    def submit_simulation(
        self, simulation: EconomySimulationCreationInput
    ) -> SubmittedSimulation:
        """Check the simulation, then have the simulation service create and start it.

        Raise the checks' errors, then the simulation service's.
        """
        self._check(
            simulation.country_id, (simulation.policy_id,), (simulation.dynamic_id,)
        )
        return self._client_factory().submit_simulation(simulation)

    def submit_report(self, report: EconomyReportCreationInput) -> SubmittedReport:
        """Check the report, then have the simulation service create and start it.

        Both the baseline's and the reform's policies are checked, the
        baseline's first, then their dynamics in the same order. Raise the
        checks' errors, then the simulation service's.
        """
        self._check(
            report.country_id,
            (report.baseline.policy_id, report.reform.policy_id),
            (report.baseline.dynamic_id, report.reform.dynamic_id),
        )
        return self._client_factory().submit_report(report)

    def submit_household_report(
        self, report: HouseholdReportCreationInput
    ) -> SubmittedReport:
        """Check the household report, then have the simulation service create it.

        Raise HouseholdCalculationCountryError unless the country's row
        allows household calculations, then HouseholdNotFoundError for a
        household the country does not store, then
        HouseholdCalculationYearError for one with no default year, then
        HouseholdCalculationInputError for one with other text for a number, then the
        policy checks' errors, then the dynamic checks' errors (in each, the
        baseline's first, and only the baseline's for a report of the
        baseline alone), then HouseholdCalculationVariablesUnknownError
        naming the listed variables the running catalog version lacks,
        SubmissionStorageError when the database or its catalog cannot be
        read, and then the simulation service's errors. Each side keeps its
        own dynamic: nothing requires the two to match.
        """
        country_id = report.country_id
        with _storage_failures():
            require_household_country(self._countries.list_countries(), country_id)
            household = self._households.get_household(
                country_id=country_id, household_id=report.household_id
            )
        require_default_year(household.default_year)
        require_stored_number_inputs(
            household.household_data, installed_country_model(country_id)
        )
        sides = [report.baseline]
        if report.reform is not None:
            sides.append(report.reform)
        require_runnable_policies(
            self._policies,
            country_id=country_id,
            policy_ids=[side.policy_id for side in sides],
        )
        require_runnable_dynamics(
            self._dynamics,
            country_id=country_id,
            dynamic_ids=[side.dynamic_id for side in sides],
        )
        self._require_known_variables(country_id, report.variables)
        return self._client_factory().submit_household_report(report)

    def submit_budget_window(
        self, report: BudgetWindowReportCreationInput
    ) -> SubmittedBudgetWindow:
        """Check the budget window, then have the simulation service create it.

        It is checked as an economy report is, then the service creates its
        runs and starts its years. Raise the checks' errors, then the
        simulation service's.
        """
        self._check(
            report.country_id,
            (report.baseline.policy_id, report.reform.policy_id),
            (report.baseline.dynamic_id, report.reform.dynamic_id),
        )
        return self._client_factory().submit_budget_window(report)

    def rerun_report(self, rerun: ReportRerunInput) -> StartedReportRun:
        """Check the stored report, have the simulation service run it again.

        Return the run the simulation service named: a new one, or one the
        request joined.

        The country is checked as for a new report of the report's kind, then
        the policies of the report's simulations, the baseline's first. A
        household report's country must allow household calculations (raise
        HouseholdCalculationCountryError otherwise); its household is not
        read again, since it stays stored while a report names it. Any other
        report's country must allow economy calculations. The variables a
        household report's re-run lists are checked last, as a new household
        report's are. Raise the checks' errors, SubmissionStorageError when
        the database or its catalog cannot be read, then the simulation
        service's errors.
        """
        self._check(
            rerun.country_id,
            rerun.policy_ids,
            require_country=_country_check(rerun.kind),
        )
        self._require_known_variables(rerun.country_id, rerun.variables)
        return self._client_factory().rerun_report(rerun)

    def create_household_run_calculations(
        self, request: HouseholdRunCalculationsInput
    ) -> CreatedHouseholdRunCalculations:
        """Check the extra calculations, then have the simulation service start them.

        Return each side's calculation the service found or created. Raise
        HouseholdCalculationCountryError unless the country's row allows
        household calculations, then HouseholdCalculationVariablesUnknownError
        naming the listed variables the running catalog version lacks,
        SubmissionStorageError when the database or its catalog cannot be
        read, then the simulation service's errors.
        """
        with _storage_failures():
            require_household_country(
                self._countries.list_countries(), request.country_id
            )
        self._require_known_variables(request.country_id, request.variables)
        return self._client_factory().create_household_run_calculations(request)


def _country_check(kind: ReportRerunKind) -> CountryCheck:
    """Return the check a new report of this kind makes of its country's row.

    A kind added to ReportRerunKind later fails mypy (a missing return) until
    it has a case here.
    """
    match kind:
        case "household":
            return require_household_country
        case "economy" | "budget_window":
            return require_economy_country
