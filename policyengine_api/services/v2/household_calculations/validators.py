"""Checks of a household calculation against values already loaded."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from policyengine_api.services.v2.household_calculations.types import (
    StoredExecutionFailure,
    StoredExecutionResult,
)
from policyengine_api.utils.household_number_validation import (
    find_refused_stored_texts,
    find_refused_texts,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping
    from uuid import UUID

    from policyengine_core.taxbenefitsystems import TaxBenefitSystem
    from pydantic import JsonValue

    from policyengine_api.services.v2.countries.types import CountryRead
    from policyengine_api.services.v2.household_calculations.types import (
        HouseholdCalculationAxis,
    )
    from policyengine_api.utils.household_number_validation import (
        UnreadableNumberInput,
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

    It gives a variable something other than one plain value or plain
    values by month of the calculation's year, holds its axes inside the
    household, or has an axis in a period other than that year. Also raised
    for any household, given or stored, with other text for a number.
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


class HouseholdCalculationVariablesUnknownError(ValueError):
    """The calculation lists variables the running catalog version lacks.

    A calculation refuses them before anything runs, as it refuses parameters
    the catalog lacks; ``unknown_variables`` lists them, sorted.
    """

    def __init__(self, unknown_variables: tuple[str, ...]) -> None:
        """Name the listed variables that are unknown."""
        self.unknown_variables = unknown_variables
        # The arguments, in order, so copy and pickle can rebuild the error.
        super().__init__(unknown_variables)

    def __str__(self) -> str:
        """Name each unknown variable."""
        return (
            "The calculation lists variables the running catalog version does "
            f"not have: {', '.join(self.unknown_variables)}"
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


def _plain_values_by_month_of(value: dict[str, JsonValue], year: int) -> bool:
    """Whether ``value`` gives months of ``year``, written YYYY-MM, a value each.

    Each month's value is one plain value (text, a number, true or false, or
    null), not an object by another period or a list.
    """
    if not value:
        return False
    for key, month_value in value.items():
        month = MONTH_KEY.fullmatch(key)
        if month is None or int(month["year"]) != year:
            return False
        if isinstance(month_value, (dict, list)):
            return False
    return True


def require_inline_household_values(
    household: Mapping[str, JsonValue], *, year: int
) -> None:
    """Raise HouseholdCalculationInputError for a value the inline form doesn't take.

    The household is a ``/calculate`` situation without axes. Each variable
    has one plain value, which is ``year``'s value, or one plain value for
    each month of ``year`` it names, keyed ``YYYY-MM``, which are sent on
    unchanged. Its axes belong in the request's own ``axes`` field. Any
    other object (keyed by another period, by no period, or by months whose
    values are objects) is refused, naming the first such variable as
    ``household.<plural>.<record>.<variable>``. A collection or record that
    is not an object, and any other value, are left to the simulation
    service's household contract, which refuses what it cannot read.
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
                if _plain_values_by_month_of(value, year):
                    continue
                location = f"household.{plural}.{record_name}.{variable_name}"
                msg = (
                    f"{location} is neither one plain value nor values by month "
                    f"of {year}. An inline household gives each variable one "
                    f"plain value for the request's year, {year}, or one plain "
                    "value for each month of that year it names, keyed like "
                    f"{year}-01."
                )
                raise HouseholdCalculationInputError(msg)


def _country_model(country_id: str) -> TaxBenefitSystem:
    """Return the installed model, which a household's values must suit."""
    from policyengine_api.country import (  # noqa: PLC0415  # importing country loads every country model; only a calculation needs one here
        COUNTRIES,
    )

    return COUNTRIES[country_id].tax_benefit_system


def require_number_inputs(country_id: str, household: dict[str, JsonValue]) -> None:
    """Raise HouseholdCalculationInputError for text where a number belongs.

    ``household`` is a ``/calculate`` situation. Text passes when it writes one
    number, or is the value of a variable that takes text in the installed
    country model; the first other one is named.
    """
    _refuse_first(find_refused_texts(household, _country_model(country_id)))


def require_stored_number_inputs(
    country_id: str, household_data: Mapping[str, Any]
) -> None:
    """Check a stored household's values as ``require_number_inputs`` does."""
    _refuse_first(find_refused_stored_texts(household_data, _country_model(country_id)))


def _refuse_first(refused: list[UnreadableNumberInput]) -> None:
    if refused:
        raise HouseholdCalculationInputError(refused[0].message)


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


def require_known_variables(
    listed_variables: Iterable[str], catalog_variables: Collection[str] | None
) -> None:
    """Raise HouseholdCalculationVariablesUnknownError for unknown listed names.

    ``catalog_variables`` holds the listed names the running catalog version
    has as variables. It is None when the running .py version has no
    published catalog for the country, so nothing could be checked, which
    passes, as it does for a policy's parameters.
    """
    if catalog_variables is None:
        return
    unknown_variables = tuple(sorted(set(listed_variables) - set(catalog_variables)))
    if unknown_variables:
        raise HouseholdCalculationVariablesUnknownError(unknown_variables)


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
