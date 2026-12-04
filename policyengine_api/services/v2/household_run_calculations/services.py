"""Request and read extra calculations of household report runs.

An extra calculation (``household_run_calculations``) calculates more of
one side's simulation run of a household report, such as
``marginal_tax_rate`` or an earnings variation. The simulation service
inserts it and its household function completes it; reading one reads the
row and never calls the simulation service. A calculation is read within its
country: one of another country's run is not found.

Requesting calculations of a report's run reads the report and run in the
country, refuses a report of another kind and a failed run, then has the
checking ``SimulationSubmissionService`` check the country and variables and
ask the simulation service, which finds each side's calculation of the same
variables and axes that hasn't failed, or creates and starts one. Each is
then read back by ID.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

from sqlalchemy.exc import SQLAlchemyError

from policyengine_api.services.v2.household_run_calculations.database_connectors.reads import (  # noqa: E501  # a module path can't be split across lines
    read_household_run_calculation,
    read_report,
    read_report_run,
)
from policyengine_api.services.v2.household_run_calculations.transformations import (
    household_run_calculation_read,
)
from policyengine_api.services.v2.household_run_calculations.types import (
    HouseholdRunCalculationsRead,
)
from policyengine_api.services.v2.household_run_calculations.validators import (
    HouseholdRunCalculationStorageError,
    HouseholdRunCalculationsUnreadableError,
    calculated_household,
    require_calculable_run,
    require_calculation,
    require_household_report,
)
from policyengine_api.services.v2.simulation_service.types import (
    HouseholdRunCalculationsInput,
    SimulationServiceUnavailableError,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.services.v2.household_calculations.types import (
        HouseholdCalculationAxis,
    )
    from policyengine_api.services.v2.household_run_calculations.database_session import (  # noqa: E501  # a module path can't be split across lines
        HouseholdRunCalculationDatabaseSession,
    )
    from policyengine_api.services.v2.household_run_calculations.types import (
        HouseholdRunCalculationRead,
    )
    from policyengine_api.services.v2.simulation_service.types import (
        CreatedHouseholdRunCalculations,
        SimulationServiceClient,
    )


@contextmanager
def _storage_failures() -> Iterator[None]:
    """Raise HouseholdRunCalculationStorageError for a failed database read."""
    try:
        yield
    except SQLAlchemyError as error:
        msg = "V2 household run calculation storage is unavailable"
        raise HouseholdRunCalculationStorageError(msg) from error


def _calculation(
    session: Session, *, country_id: str, calculation_id: UUID
) -> HouseholdRunCalculationRead:
    """Return the country's calculation, with its household once it has succeeded.

    Raise what ``V2HouseholdRunCalculationService.get_calculation`` raises,
    except HouseholdRunCalculationStorageError.
    """
    calculation = require_calculation(
        read_household_run_calculation(
            session, country_id=country_id, calculation_id=calculation_id
        ),
        calculation_id=calculation_id,
    )
    return household_run_calculation_read(
        calculation, calculated_household(calculation)
    )


class V2HouseholdRunCalculationService:
    """Request extra calculations of household report runs, and read them."""

    def __init__(
        self,
        database_session: HouseholdRunCalculationDatabaseSession,
        *,
        submissions: SimulationServiceClient | None = None,
    ) -> None:
        """Read through ``database_session``; request through ``submissions``.

        ``submissions`` is the checking ``SimulationSubmissionService``;
        without it, requesting calculations raises
        SimulationServiceUnavailableError.
        """
        self._database_session = database_session
        self._submissions = submissions

    def get_calculation(
        self, *, country_id: str, calculation_id: UUID
    ) -> HouseholdRunCalculationRead:
        """Return the country's calculation, with its household once it has succeeded.

        Raise HouseholdRunCalculationNotFoundError when no calculation of that
        ID is of one of the country's runs,
        HouseholdRunCalculationResultUnreadableError when a succeeded one's
        result cannot be read, and HouseholdRunCalculationStorageError when
        the database cannot be read.
        """
        with _storage_failures(), self._database_session.read() as session:
            return _calculation(
                session, country_id=country_id, calculation_id=calculation_id
            )

    def create_calculations(
        self,
        *,
        country_id: str,
        report_id: UUID,
        run_id: UUID,
        variables: Sequence[str],
        axes: list[list[HouseholdCalculationAxis]] | None,
    ) -> HouseholdRunCalculationsRead:
        """Request each side's calculation of the country's household report run.

        The simulation service calculates ``variables`` for each side's
        stored household, as entered or varied along ``axes``; it finds a
        calculation of the same variables and axes that hasn't failed, or
        creates and starts one. Return both, read back by ID.

        Raise StoredReportNotFoundError when the country has no such report,
        HouseholdCalculationsNotAvailableError for a report of another kind,
        ReportRunNotFoundError when the report has no such run and
        ReportRunFailedError for a failed one, each before the simulation
        service is asked; HouseholdRunCalculationStorageError when the report
        cannot be read; SimulationServiceUnavailableError when the service is
        not configured here; the submission's checks' and the simulation
        service's errors (see
        ``SimulationSubmissionService.create_household_run_calculations``);
        and HouseholdRunCalculationsUnreadableError, caused by the read's own
        error, when the calculations cannot be read back.
        """
        if self._submissions is None:
            msg = "The simulation service is not configured here"
            raise SimulationServiceUnavailableError(msg)
        with _storage_failures(), self._database_session.read() as session:
            require_household_report(
                read_report(session, country_id=country_id, report_id=report_id),
                country_id=country_id,
                report_id=report_id,
            )
            require_calculable_run(
                read_report_run(session, report_id=report_id, run_id=run_id),
                report_id=report_id,
                run_id=run_id,
            )
        created = self._submissions.create_household_run_calculations(
            HouseholdRunCalculationsInput(
                country_id=country_id,
                report_id=report_id,
                report_run_id=run_id,
                variables=tuple(variables),
                axes=axes,
            )
        )
        try:
            return self._read_created(country_id, created)
        except Exception as error:
            # The calculations exist whatever failed, so the caller reads them.
            raise HouseholdRunCalculationsUnreadableError(
                country_id=country_id,
                report_id=report_id,
                run_id=run_id,
                baseline_calculation_id=created.baseline_calculation_id,
                reform_calculation_id=created.reform_calculation_id,
            ) from error

    def _read_created(
        self, country_id: str, created: CreatedHouseholdRunCalculations
    ) -> HouseholdRunCalculationsRead:
        """Read each side's calculation the simulation service named.

        A report comparing a policy with itself names one calculation on both
        sides, which is read once.
        """
        with self._database_session.read() as session:
            baseline = _calculation(
                session,
                country_id=country_id,
                calculation_id=created.baseline_calculation_id,
            )
            reform_id = created.reform_calculation_id
            if reform_id is None:
                reform = None
            elif reform_id == baseline.id:
                reform = baseline
            else:
                reform = _calculation(
                    session, country_id=country_id, calculation_id=reform_id
                )
        return HouseholdRunCalculationsRead(baseline=baseline, reform=reform)
