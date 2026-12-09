"""Deterministic conversions for the user-report household links.

The copy into another year ports app v3's ``copyHouseholdToYear``
(``app/src/pages/reportBuilder/utils/changeReportYear.ts``) and its helpers
``householdInputYears`` and ``isYearValueMap``
(``app/src/models/household/utils.ts``) to API v2's household document: the
``people`` and each entity collection are lists of records whose ``values``
map variable names to values.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from policyengine_api.services.v2.simulation_service.types import (
    HouseholdPolicyChoice,
    HouseholdReportCreationInput,
)
from policyengine_api.services.v2.user_report_households.types import (
    HouseholdContent,
    HouseholdCopyRefusedError,
    UserReportHouseholdRead,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from uuid import UUID

    from policyengine_api.data.v2.models import UserReportUserHousehold
    from policyengine_api.services.v2.user_report_households.types import (
        ReportSide,
    )
    from policyengine_api.supported_countries import SupportedCountryId

# A year map's keys, as app v3 matches them: four ASCII digits.
YEAR_KEY = re.compile(r"[0-9]{4}")
# The key of a value that holds for every period.
ETERNITY = "ETERNITY"


def _is_scalar(value: object) -> bool:
    return value is None or isinstance(value, str | int | float | bool)


def is_year_map(value: object) -> bool:
    """Return whether ``value`` is a non-empty object of scalars by four-digit year."""
    return (
        isinstance(value, dict)
        and bool(value)
        and all(
            isinstance(key, str) and YEAR_KEY.fullmatch(key) is not None
            for key in value
        )
        and all(_is_scalar(item) for item in value.values())
    )


def _record_values(household_data: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Yield the ``values`` of every record of the people and each entity collection."""
    for collection in household_data.values():
        if not isinstance(collection, list):
            continue
        for record in collection:
            if isinstance(record, dict) and isinstance(record.get("values"), dict):
                yield record["values"]


def household_input_years(household_data: dict[str, Any]) -> frozenset[str]:
    """Return the keys of every year map in every record's values."""
    return frozenset(
        year
        for values in _record_values(household_data)
        for value in values.values()
        if is_year_map(value)
        for year in value
    )


def needs_copy_into_year(household: HouseholdContent, year: int) -> bool:
    """Return whether the household must be copied to be calculated in ``year``.

    It needs no copy when its default year is ``year`` and every input year
    is ``year``.
    """
    return household.default_year != year or not household_input_years(
        household.household_data
    ) <= {str(year)}


def _copied_value(variable: str, value: object, year_key: str) -> object:
    """Return a value as the copy holds it, or refuse a value by another period."""
    if not isinstance(value, dict):
        return value
    if is_year_map(value):
        return {year_key: next(iter(value.values()))}
    if set(value) != {ETERNITY}:
        msg = (
            f"The household's value of {variable!r} is set by a period other "
            "than a year or ETERNITY: changing the year would leave it in the "
            "old year, so the household can't be copied"
        )
        raise HouseholdCopyRefusedError(msg)
    return value


def _copied_collection(collection: object, year_key: str) -> object:
    """Return a collection of the document with each record's values copied."""
    if not isinstance(collection, list):
        return collection
    return [
        {
            **record,
            "values": {
                variable: _copied_value(variable, value, year_key)
                for variable, value in record["values"].items()
            },
        }
        if isinstance(record, dict) and isinstance(record.get("values"), dict)
        else record
        for record in collection
    ]


def copy_household_into_year(
    household: HouseholdContent, year: int
) -> HouseholdContent:
    """Return the household to calculate in ``year``: itself, or a copy moved there.

    A household that needs no copy (``needs_copy_into_year``) is returned as
    it is. Otherwise each year map becomes ``{year: its one value}``, plain
    values and values keyed only by ``ETERNITY`` stay, and the default year
    becomes ``year``; nothing is aged or uprated. Raise
    HouseholdCopyRefusedError when the household has inputs for more than
    one year, which leaves no single year to move, or a value that is an
    object but neither a year map nor keyed only by ``ETERNITY``, such as a
    value by month, which would stay in the old year.
    """
    if not needs_copy_into_year(household, year):
        return household
    input_years = household_input_years(household.household_data)
    if len(input_years) > 1:
        msg = (
            f"The household has inputs for more than one year "
            f"({', '.join(sorted(input_years))}): changing the year can't "
            "choose which values to copy"
        )
        raise HouseholdCopyRefusedError(msg)
    year_key = str(year)
    return HouseholdContent(
        default_year=year,
        household_data={
            name: _copied_collection(collection, year_key)
            for name, collection in household.household_data.items()
        },
    )


def user_report_household_read(
    row: UserReportUserHousehold, *, household_id: UUID
) -> UserReportHouseholdRead:
    """Return a link row as the service answers it, with its report's household."""
    return UserReportHouseholdRead(
        id=row.id,
        user_report_id=row.user_report_id,
        user_household_id=row.user_household_id,
        year=row.year,
        report_id=row.report_id,
        household_id=household_id,
        current_run_id=row.current_report_run_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _policy_choice(side: ReportSide) -> HouseholdPolicyChoice:
    return HouseholdPolicyChoice(policy_id=side.policy_id, dynamic_id=side.dynamic_id)


def household_report_creation_input(
    *,
    country_id: SupportedCountryId,
    household_id: UUID,
    baseline: ReportSide,
    reform: ReportSide | None,
    variables: list[str] | None,
) -> HouseholdReportCreationInput:
    """Return the household report of a household under a report's two sides.

    Each side takes the policy and dynamic of the society-wide report's
    simulation; a report without a reform simulation gives a household
    report of the baseline alone.
    """
    return HouseholdReportCreationInput(
        kind="household",
        country_id=country_id,
        household_id=household_id,
        baseline=_policy_choice(baseline),
        reform=None if reform is None else _policy_choice(reform),
        variables=variables,
    )
