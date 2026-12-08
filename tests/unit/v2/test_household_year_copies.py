"""Copying a household into the year a society-wide report links it for.

A port of app v3's ``copyHouseholdToYear``: a household whose default year
and every input year are the link's year is used as it is; any other is
copied, each yearly value moving to the link's year. API v1 refuses a
household with inputs for more than one year, as the app does, and also one
holding a value by a period other than a year or ``ETERNITY``, which the
copy would leave in the old year.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from policyengine_api.services.v2.user_report_households.transformations import (
    copy_household_into_year,
    household_input_years,
    is_year_map,
    needs_copy_into_year,
)
from policyengine_api.services.v2.user_report_households.types import (
    HouseholdContent,
    HouseholdCopyRefusedError,
)


def household(
    person_values: dict[str, Any],
    *,
    default_year: int | None = 2026,
    household_values: dict[str, Any] | None = None,
) -> HouseholdContent:
    """Return a US household of one person in one household, with these values."""
    return HouseholdContent(
        default_year=default_year,
        household_data={
            "people": [
                {
                    "id": "person-1",
                    "source_name": "you",
                    "values": person_values,
                    "memberships": {"household": "household-1"},
                }
            ],
            "household": [
                {
                    "id": "household-1",
                    "values": household_values or {},
                }
            ],
        },
    )


def person_values(copied: HouseholdContent) -> dict[str, Any]:
    return copied.household_data["people"][0]["values"]


@pytest.mark.parametrize(
    "value",
    [
        {"2026": 40},
        {"2026": None},
        {"2026": "single", "2027": True},
        {"1999": 1.5},
    ],
)
def test_an_object_of_scalars_by_four_digit_year_is_a_year_map(value: Any) -> None:
    assert is_year_map(value)


@pytest.mark.parametrize(
    "value",
    [
        {},
        {"26": 40},
        {"20260": 40},
        {"2026-01": 40},
        {"ETERNITY": 40},
        {"2026": [40]},
        {"2026": {"amount": 40}},
        # Full-width digits: app v3's pattern matches ASCII digits only.
        {"\uff12\uff10\uff12\uff16": 40},
        [40],
        40,
        "2026",
        None,
    ],
)
def test_any_other_value_is_not_a_year_map(value: Any) -> None:
    assert not is_year_map(value)


def test_the_input_years_are_every_year_map_key_of_every_record() -> None:
    content = household(
        {"age": {"2026": 40}, "is_blind": False},
        household_values={"state_code": {"2025": "CA"}, "county": "LA"},
    )

    assert household_input_years(content.household_data) == frozenset({"2025", "2026"})


def test_a_household_of_the_links_year_is_used_as_it_is() -> None:
    content = household({"age": {"2026": 40}, "is_blind": False})

    assert not needs_copy_into_year(content, 2026)
    assert copy_household_into_year(content, 2026) is content


def test_a_household_without_year_maps_needs_no_copy_in_its_default_year() -> None:
    content = household({"is_blind": False})

    assert not needs_copy_into_year(content, 2026)
    assert needs_copy_into_year(content, 2027)


def test_a_household_from_another_year_is_copied_into_the_links_year() -> None:
    content = household(
        {
            "age": {"2026": 40},
            "employment_income": {"2026": 50_000.5},
            "is_blind": False,
            "name": "you",
            "immigration_status": {"ETERNITY": "CITIZEN"},
        },
        household_values={"state_code": {"2026": "CA"}},
    )
    content.household_data["spm"] = {"geography_kind": "national"}
    original = copy.deepcopy(content.household_data)

    copied = copy_household_into_year(content, 2027)

    assert copied.default_year == 2027
    assert person_values(copied) == {
        "age": {"2027": 40},
        "employment_income": {"2027": 50_000.5},
        "is_blind": False,
        "name": "you",
        "immigration_status": {"ETERNITY": "CITIZEN"},
    }
    assert copied.household_data["household"][0] == {
        "id": "household-1",
        "values": {"state_code": {"2027": "CA"}},
    }
    assert copied.household_data["people"][0]["memberships"] == {
        "household": "household-1"
    }
    assert copied.household_data["spm"] == {"geography_kind": "national"}
    # The household it was copied from is unchanged.
    assert content.household_data == original
    assert content.default_year == 2026


def test_a_household_whose_default_year_differs_is_copied_with_its_values() -> None:
    content = household({"age": {"2027": 40}}, default_year=2026)

    assert needs_copy_into_year(content, 2027)
    copied = copy_household_into_year(content, 2027)

    assert copied.default_year == 2027
    assert person_values(copied) == {"age": {"2027": 40}}


def test_a_household_without_a_default_year_is_copied() -> None:
    content = household({"age": {"2027": 40}}, default_year=None)

    assert needs_copy_into_year(content, 2027)
    assert copy_household_into_year(content, 2027).default_year == 2027


@pytest.mark.parametrize(
    ("values", "household_values"),
    [
        ({"age": {"2025": 39}, "employment_income": {"2026": 1_000}}, None),
        ({"age": {"2025": 39, "2026": 40}}, None),
        ({"age": {"2026": 40}}, {"state_code": {"2025": "CA"}}),
    ],
)
def test_a_household_with_inputs_for_several_years_is_refused(
    values: dict[str, Any], household_values: dict[str, Any] | None
) -> None:
    content = household(values, household_values=household_values)

    with pytest.raises(HouseholdCopyRefusedError) as refused:
        copy_household_into_year(content, 2027)

    assert "inputs for more than one year" in str(refused.value)
    assert "can't choose which values to copy" in str(refused.value)


def test_inputs_for_several_years_are_refused_even_in_one_of_those_years() -> None:
    content = household({"age": {"2025": 39}, "employment_income": {"2026": 1}})

    assert needs_copy_into_year(content, 2026)
    with pytest.raises(HouseholdCopyRefusedError):
        copy_household_into_year(content, 2026)


@pytest.mark.parametrize(
    "value",
    [
        {"2026-01": 100},
        {"2026": {"amount": 100}},
        {"2026": [100]},
        {},
        {"ETERNITY": "CITIZEN", "2026": "CITIZEN"},
    ],
)
def test_a_value_by_another_period_is_refused(value: Any) -> None:
    content = household({"employment_income": value})

    with pytest.raises(HouseholdCopyRefusedError) as refused:
        copy_household_into_year(content, 2027)

    assert "employment_income" in str(refused.value)


def test_a_value_by_another_period_is_kept_when_no_copy_is_needed() -> None:
    content = household({"employment_income": {"2026-01": 100}})

    assert not needs_copy_into_year(content, 2026)
    assert copy_household_into_year(content, 2026) is content


def test_eternity_values_are_copied_unchanged() -> None:
    content = household({"immigration_status": {"ETERNITY": "CITIZEN"}})

    copied = copy_household_into_year(content, 2030)

    assert person_values(copied) == {"immigration_status": {"ETERNITY": "CITIZEN"}}
    assert copied.default_year == 2030
