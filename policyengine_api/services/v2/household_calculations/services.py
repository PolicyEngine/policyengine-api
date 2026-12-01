"""Calculate households through the simulation service, and read the results.

Submitting a stored household's calculation checks, in order, that the
country's ``countries`` row allows household calculations (a household-only
country does), that the stored household and policy exist in that country,
through the same services as ``/v2/households`` and ``/v2/policies`` (so one
of another country, or none, is not found), that the household has a
default year, and that the policy sets no parameter the running catalog
version lacks. A
dynamic the calculation names is then checked as an economy simulation's
is, by ``simulation_service.services.require_runnable_dynamics`` through the
same service as ``/v2/dynamics``: stored in the country, and setting no
parameter the running catalog version lacks. Only then does it send the
simulation service the IDs and options. The simulation service reads the
household, the policy's and the dynamic's parameter values and the catalog
version from API v1's tables itself, inserts the job and calculates the
household's default year; each submission creates a new job.

A household given in the request, with the parameter values given with it,
is checked instead as the inline form requires: one plain value per
variable, or values by month of the request's year (no other periods), no
axes inside the household, and no axis in a period other than the year.
Then the country must allow household calculations, and the running
catalog version must have every parameter the values set, as a policy or a
dynamic parameter: ``/calculate``
accepts the model's assumptions in a policy, and the inline form names no
dynamic. Nothing is read from or written to the households and policies
tables; the simulation service is sent the household, the values, the year
and the options, and records the job with no household or policy ID.

Reading a calculation reads its job from ``household_jobs``, which the
simulation service inserts and its household function completes; it never
calls the simulation service.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

from sqlalchemy.exc import SQLAlchemyError

from policyengine_api.data.v2.catalog.catalog_selection_validation import (
    MetadataCatalogUnavailableError,
)
from policyengine_api.services.v2.household_calculations.database_connectors import (
    reads as household_job_reads,
)
from policyengine_api.services.v2.household_calculations.transformations import (
    household_calculation_read,
    household_calculation_submitted,
)
from policyengine_api.services.v2.household_calculations.types import (
    InlineHouseholdCalculationInput,
)
from policyengine_api.services.v2.household_calculations.validators import (
    HouseholdCalculationNotFoundError,
    HouseholdCalculationStorageError,
    require_axes_in_year,
    require_default_year,
    require_household_country,
    require_inline_household_values,
    require_inline_policy_parameters_present,
    stored_household_outcome,
)
from policyengine_api.services.v2.policies.validators import (
    require_policy_parameters_present,
)
from policyengine_api.services.v2.simulation_service.validators import (
    SubmissionStorageError,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from uuid import UUID

    from policyengine_api.services.v2.household_calculations.database_session import (
        HouseholdCalculationDatabaseSession,
    )
    from policyengine_api.services.v2.household_calculations.types import (
        HouseholdCalculationInput,
        HouseholdCalculationRead,
        HouseholdCalculationSources,
        HouseholdCalculationSubmission,
        HouseholdCalculationSubmitted,
        HouseholdCalculationSubmitter,
    )


@contextmanager
def _storage_failures() -> Iterator[None]:
    """Raise HouseholdCalculationStorageError for a failed database read.

    That includes the policy check's catalog query, which the policy service
    reports as MetadataCatalogUnavailableError, and the dynamic check's
    reads, which ``require_runnable_dynamics`` reports as
    SubmissionStorageError.
    """
    try:
        yield
    except (
        SQLAlchemyError,
        MetadataCatalogUnavailableError,
        SubmissionStorageError,
    ) as error:
        msg = "V2 household calculation storage is unavailable"
        raise HouseholdCalculationStorageError(msg) from error


class V2HouseholdCalculationService:
    """Submit household calculations to the simulation service and read them."""

    def __init__(
        self,
        *,
        sources: HouseholdCalculationSources,
        database_session: HouseholdCalculationDatabaseSession,
        simulation_factory: Callable[[], HouseholdCalculationSubmitter],
    ) -> None:
        """Read through these services and sessions for one request.

        A submission is checked against ``sources``; a read reads only
        ``database_session``. ``simulation_factory`` returns the simulation
        service's client only once a submission is sent to it, so a request
        the Public API refuses gets its own answer even when the simulation
        service is not configured, and a read never needs it.
        """
        self._sources = sources
        self._database_session = database_session
        self._simulation_factory = simulation_factory

    def submit_calculation(
        self, calculation: HouseholdCalculationSubmission
    ) -> HouseholdCalculationSubmitted:
        """Send the calculation to the simulation service and return its new job.

        For a stored household, raise HouseholdCalculationCountryError,
        HouseholdNotFoundError, PolicyNotFoundError,
        HouseholdCalculationYearError, PolicyParametersMissingError,
        DynamicNotFoundError or DynamicParametersMissingError, in that
        order, before anything is sent. For a household given in the
        request, raise HouseholdCalculationInputError,
        HouseholdCalculationCountryError or
        InlinePolicyParametersMissingError, in that order. Raise
        HouseholdCalculationStorageError when the database cannot be read,
        and the simulation service's errors when it refuses the calculation.
        """
        if isinstance(calculation, InlineHouseholdCalculationInput):
            return self._submit_inline_calculation(calculation)
        return self._submit_stored_calculation(calculation)

    def _submit_inline_calculation(
        self, calculation: InlineHouseholdCalculationInput
    ) -> HouseholdCalculationSubmitted:
        """Check a household given in the request, then send it."""
        require_inline_household_values(calculation.household, year=calculation.year)
        require_axes_in_year(calculation.axes, year=calculation.year)
        country_id = calculation.country_id
        sources = self._sources
        with _storage_failures():
            require_household_country(sources.countries.list_countries(), country_id)
            missing_parameters = (
                sources.policies.parameters_missing_from_running_catalog(
                    country_id=country_id,
                    parameter_names=tuple(calculation.policy or ()),
                )
            )
        require_inline_policy_parameters_present(missing_parameters)
        accepted = self._simulation_factory().submit(calculation)
        return household_calculation_submitted(
            calculation, accepted, year=calculation.year
        )

    def _submit_stored_calculation(
        self, calculation: HouseholdCalculationInput
    ) -> HouseholdCalculationSubmitted:
        """Check a stored household, policy and dynamic, then send their IDs."""
        # Imported here: ruff's banned-module-level-imports lists every v2
        # services module, so each loads only when a request uses it.
        from policyengine_api.services.v2.simulation_service.services import (
            require_runnable_dynamics,
        )

        country_id = calculation.country_id
        sources = self._sources
        with _storage_failures():
            require_household_country(sources.countries.list_countries(), country_id)
            household = sources.households.get_household(
                country_id=country_id, household_id=calculation.household_id
            )
            policy = (
                None
                if calculation.policy_id is None
                else sources.policies.get_policy(
                    country_id=country_id, policy_id=calculation.policy_id
                )
            )
        year = require_default_year(household.default_year)
        if policy is not None:
            require_policy_parameters_present(policy.id, policy.missing_parameters)
        with _storage_failures():
            require_runnable_dynamics(
                sources.dynamics,
                country_id=country_id,
                dynamic_ids=(calculation.dynamic_id,),
            )
        accepted = self._simulation_factory().submit(calculation)
        return household_calculation_submitted(calculation, accepted, year=year)

    def get_calculation(self, calculation_id: UUID) -> HouseholdCalculationRead:
        """Return the calculation household_jobs records.

        Raise HouseholdCalculationNotFoundError when there is no such job,
        HouseholdCalculationResultUnreadableError when a succeeded job's
        result cannot be read, and HouseholdCalculationStorageError when the
        database cannot be read.
        """
        with _storage_failures(), self._database_session.read() as session:
            job = household_job_reads.read_household_job(session, calculation_id)
            if job is None:
                msg = f"Household calculation {calculation_id} not found."
                raise HouseholdCalculationNotFoundError(msg)
            return household_calculation_read(
                job, stored_household_outcome(job.id, job.status, job.result)
            )
