"""Checks of a household calculation against values already loaded."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from pydantic import ValidationError

from policyengine_api.services.v2.household_calculations.types import (
    StoredExecutionFailure,
    StoredExecutionResult,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from uuid import UUID

    from pydantic import JsonValue

    from policyengine_api.services.v2.countries.types import CountryRead
    from policyengine_api.services.v2.household_calculations.types import (
        HouseholdCalculationAxis,
    )

# The key under which a /calculate situation lists the groups' members; its
# value is a list of names, not a variable's value.
MEMBERS_KEY = "members"
# The key under which a /calculate situation holds its axes, which the inline
# request takes in its own axes field instead.
SITUATION_AXES_KEY = "axes"
# A month as a situation's period key, such as 2026-01: four digits of year
# and two of month.
MONTH_KEY = re.compile(r"(?P<year>[0-9]{4})-(?:0[1-9]|1[0-2])")


class HouseholdCalculationCountryError(ValueError):
    """The country does not offer household calculations."""


class HouseholdCalculationYearError(ValueError):
    """The household has no default year to calculate."""


class HouseholdCalculationInputError(ValueError):
    """A household given in the request breaks a rule of the inline form.

    It gives a value by period, holds its axes inside the household, or has
    an axis in a period other than the calculation's year.
    """


class InlinePolicyParametersMissingError(ValueError):
    """Parameter values given in the request set parameters the catalog lacks.

    The running catalog version has them neither as policy nor as dynamic
    parameters. A calculation refuses them before anything runs, as it
    refuses such a stored policy; ``missing_parameters`` lists them, sorted.
    """

    def __init__(self, missing_parameters: tuple[str, ...]) -> None:
        """Name the parameters the values set that are missing."""
        self.missing_parameters = missing_parameters
        # The arguments, in order, so copy and pickle can rebuild the error.
        super().__init__(missing_parameters)

    def __str__(self) -> str:
        """Name each missing parameter."""
        return (
            "The policy sets parameters the running catalog version does not "
            f"have: {', '.join(self.missing_parameters)}"
        )


class HouseholdCalculationNotFoundError(LookupError):
    """household_jobs has no job with this ID."""


class HouseholdCalculationResultUnreadableError(RuntimeError):
    """A succeeded job's stored result is not one result document the API reads."""


class HouseholdCalculationStorageError(RuntimeError):
    """The v2 database could not be read while handling a household calculation."""


def require_household_country(
    countries: Iterable[CountryRead], country_id: str
) -> None:
    """Raise HouseholdCalculationCountryError unless the country calculates households.

    A household-only country (household calculations without society-wide
    reports) passes; a country without a ``countries`` row does not.
    """
    for country in countries:
        if country.id == country_id and country.household_enabled:
            return
    msg = f"Household calculations are not available for country {country_id}."
    raise HouseholdCalculationCountryError(msg)


def require_default_year(default_year: int | None) -> int:
    """Return the household's default year, or raise HouseholdCalculationYearError.

    The simulation service calculates that year, the year the household's
    values name.
    """
    if default_year is None:
        msg = "This household has no default year to calculate."
        raise HouseholdCalculationYearError(msg)
    return default_year


def _keyed_by_months_of(value: dict[str, JsonValue], year: int) -> bool:
    """Whether every key of ``value`` is a month of ``year``, written YYYY-MM."""
    if not value:
        return False
    for key in value:
        month = MONTH_KEY.fullmatch(key)
        if month is None or int(month["year"]) != year:
            return False
    return True


def require_inline_household_values(
    household: Mapping[str, JsonValue], *, year: int
) -> None:
    """Raise HouseholdCalculationInputError for a value the inline form doesn't take.

    The household is a ``/calculate`` situation without axes. Each variable
    has one plain value, which is ``year``'s value, or values by month of
    ``year``, keyed ``YYYY-MM``, which are sent on unchanged. Its axes
    belong in the request's own ``axes`` field. A value given by any other
    period (an object keyed otherwise, or by no period) is refused, naming
    the first such value as ``household.<plural>.<record>.<variable>``. A
    collection or record that is not an object, and any other value, are
    left to the simulation service's household contract, which refuses what
    it cannot read.
    """
    if SITUATION_AXES_KEY in household:
        msg = (
            "household.axes is not accepted: send the axes in the request's axes field."
        )
        raise HouseholdCalculationInputError(msg)
    for plural, records in household.items():
        if not isinstance(records, dict):
            continue
        for record_name, record in records.items():
            if not isinstance(record, dict):
                continue
            for variable_name, value in record.items():
                if variable_name == MEMBERS_KEY or not isinstance(value, dict):
                    continue
                if _keyed_by_months_of(value, year):
                    continue
                location = f"household.{plural}.{record_name}.{variable_name}"
                msg = (
                    f"{location} is given by period. An inline household gives "
                    "each variable one plain value for the request's year, "
                    f"{year}, or values by month of that year, keyed like "
                    f"{year}-01."
                )
                raise HouseholdCalculationInputError(msg)


def require_inline_policy_parameters_present(
    missing_parameters: tuple[str, ...] | None,
) -> None:
    """Raise InlinePolicyParametersMissingError when the values set missing parameters.

    ``missing_parameters`` is None when the running .py version has no
    published catalog for the country, so nothing could be checked, which
    passes, as it does for a stored policy.
    """
    if missing_parameters:
        raise InlinePolicyParametersMissingError(missing_parameters)


def require_axes_in_year(
    axes: Iterable[Iterable[HouseholdCalculationAxis]] | None, *, year: int
) -> None:
    """Raise HouseholdCalculationInputError for an axis in another period than ``year``.

    An inline household's values are all ``year``'s, so its axes vary
    ``year`` too: an axis gives no period, or the year itself, as text or a
    number. The first other one is named as ``axes[<group>][<axis>].period``.
    """
    for group_index, group in enumerate(axes or ()):
        for axis_index, axis in enumerate(group):
            if axis.period is None or str(axis.period) == str(year):
                continue
            msg = (
                f"axes[{group_index}][{axis_index}].period is {axis.period!r}. "
                "An inline household's axes vary the request's year: give no "
                f"period, or {year}."
            )
            raise HouseholdCalculationInputError(msg)


def stored_household_outcome(
    job_id: UUID, status: str, document: object
) -> StoredExecutionResult | StoredExecutionFailure | None:
    """Return a job's stored result document, read as its status says.

    An unfinished job's result is not read. A succeeded job must hold a
    version 1 ``HouseholdExecutionResult`` with its policy's calculated
    household, or HouseholdCalculationResultUnreadableError is raised. A
    failed job holds a version 1 ``HouseholdExecutionFailure``, or None when
    it failed without one; any other document is read as none, since the
    job's error message still says why it failed.
    """
    if status == "succeeded":
        try:
            return StoredExecutionResult.model_validate(document)
        except ValidationError as error:
            msg = f"Household calculation {job_id} has an unreadable result."
            raise HouseholdCalculationResultUnreadableError(msg) from error
    if status == "failed" and document is not None:
        try:
            return StoredExecutionFailure.model_validate(document)
        except ValidationError:
            return None
    return None
