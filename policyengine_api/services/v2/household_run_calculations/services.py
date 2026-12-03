"""Read extra calculations of household report runs.

An extra calculation (``household_run_calculations``) calculates more of
one side's simulation run of a household report, such as
``marginal_tax_rate`` or an earnings variation. The simulation service
inserts it and its household function completes it; reading one reads the
row and never calls the simulation service. A calculation is read within its
country: one of another country's run is not found.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

from sqlalchemy.exc import SQLAlchemyError

from policyengine_api.services.v2.household_run_calculations.database_connectors.reads import (  # noqa: E501  # a module path can't be split across lines
    read_household_run_calculation,
)
from policyengine_api.services.v2.household_run_calculations.transformations import (
    household_run_calculation_read,
)
from policyengine_api.services.v2.household_run_calculations.validators import (
    HouseholdRunCalculationStorageError,
    calculated_household,
    require_calculation,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from uuid import UUID

    from policyengine_api.services.v2.household_run_calculations.database_session import (  # noqa: E501  # a module path can't be split across lines
        HouseholdRunCalculationDatabaseSession,
    )
    from policyengine_api.services.v2.household_run_calculations.types import (
        HouseholdRunCalculationRead,
    )


@contextmanager
def _storage_failures() -> Iterator[None]:
    """Raise HouseholdRunCalculationStorageError for a failed database read."""
    try:
        yield
    except SQLAlchemyError as error:
        msg = "V2 household run calculation storage is unavailable"
        raise HouseholdRunCalculationStorageError(msg) from error


class V2HouseholdRunCalculationService:
    """Read extra calculations of household report runs from the v2 tables."""

    def __init__(
        self, database_session: HouseholdRunCalculationDatabaseSession
    ) -> None:
        """Read through ``database_session``."""
        self._database_session = database_session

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
            calculation = require_calculation(
                read_household_run_calculation(
                    session, country_id=country_id, calculation_id=calculation_id
                ),
                calculation_id=calculation_id,
            )
            return household_run_calculation_read(
                calculation, calculated_household(calculation)
            )
