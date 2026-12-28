"""How a household's period keys and number values reach the country model.

Each case is one of the rules agreed in PolicyEngine/policyengine-household-api
issue #1720. Input that a later release will refuse still calculates, with a
warning.
"""

import copy

import pytest
from policyengine_core.errors import SituationParsingError

from policyengine_api.country import COUNTRIES

MONTHS = [f"2026-{month:02d}" for month in range(1, 13)]
INCOME = ("spm_units", "unit", "snap_earned_income")
WAGES = ("people", "adult", "employment_income")
PARTNER_WAGES = ("people", "partner", "employment_income")
PREGNANCY_MONTH = ("people", "adult", "current_pregnancy_month")
PARTNER_PREGNANCY_MONTH = ("people", "partner", "current_pregnancy_month")
VEHICLES = ("households", "unit", "household_vehicles_owned")
LATER = "will be refused in a later release"


def _household(*inputs, people=("adult",)):
    household = {
        "people": {person: {"age": {"2026": 34}} for person in people},
        **{
            plural: {"unit": {"members": list(people)}}
            for plural in (
                "tax_units",
                "spm_units",
                "households",
                "families",
                "marital_units",
            )
        },
    }
    household["households"]["unit"]["state_name"] = {"2026": "WA"}
    for (plural, entity_id, variable), values in inputs:
        household[plural][entity_id].setdefault(variable, {}).update(values)
    return household


def _values(*inputs, read, people=("adult",), **household_fields):
    """Return what each period in ``read`` reads for its variable."""
    household = _household(
        *inputs,
        *((slot, dict.fromkeys(periods)) for slot, periods in read),
        people=people,
    )
    result = COUNTRIES["us"].calculate({**household, **household_fields}, {})
    return [
        [result.household[plural][entity_id][variable][period] for period in periods]
        for (plural, entity_id, variable), periods in read
    ]


def _warnings(*inputs, **household_fields):
    return (
        COUNTRIES["us"]
        .calculate({**_household(*inputs), **household_fields}, {})
        .warnings
    )


def test_two_people_spelling_a_year_differently_keep_their_income():
    values = _values(
        (WAGES, {"2026": 50000}),
        (PARTNER_WAGES, {"year:2026": 30000}),
        read=[(WAGES, ["2026-01"]), (PARTNER_WAGES, ["2026-01"])],
        people=("adult", "partner"),
    )

    assert values == [[pytest.approx(50000 / 12)], [2500.0]]


@pytest.mark.parametrize("month_key", ["2026-1", "month:2026-01"])
def test_a_month_in_another_spelling_overrides_the_year(month_key):
    receives_snap = ("spm_units", "unit", "receives_snap")

    values = _values(
        (receives_snap, {"2026": True, month_key: False}),
        read=[(receives_snap, ["2026-01", "2026-02"])],
    )

    assert values == [[False, True]]


def test_a_month_of_a_level_overrides_that_month_only():
    values = _values(
        (PREGNANCY_MONTH, {"2026": 5, "2026-06": 7}),
        read=[(PREGNANCY_MONTH, ["2026-05", "month:2026-06", "2026-07"])],
    )

    assert values == [[5, 7, 5]]


def test_one_persons_month_leaves_another_persons_year():
    values = _values(
        (PREGNANCY_MONTH, {"2026": 5, "2026-06": 7}),
        (PARTNER_PREGNANCY_MONTH, {"2026": 3}),
        read=[(PARTNER_PREGNANCY_MONTH, MONTHS)],
        people=("adult", "partner"),
    )

    assert values == [[3] * 12]


def test_months_of_one_unit_are_not_taken_from_anothers_total():
    household = _household((INCOME, {"2026-01": 1100}), people=("adult", "partner"))
    household["spm_units"] = {
        "unit": {**household["spm_units"]["unit"], "members": ["adult"]},
        "other": {
            "members": ["partner"],
            "snap_earned_income": {"2026": 1200, "2026-01": None, "2026-02": None},
        },
    }
    household["spm_units"]["unit"]["snap_earned_income"]["2026-02"] = None

    units = COUNTRIES["us"].calculate(household, {}).household["spm_units"]

    assert units["unit"]["snap_earned_income"]["2026-02"] == 0
    assert units["other"]["snap_earned_income"] == {
        "2026": 1200,
        "2026-01": 100,
        "2026-02": 100,
    }


def test_the_rest_of_a_total_is_shared_across_the_other_months():
    values = _values(
        (INCOME, {"2026": "1200", "2026-06": "600"}),
        read=[(INCOME, ["2026-01", "2026-07", "year:2026"])],
    )

    share = pytest.approx(600 / 11)
    assert values == [[share, share, pytest.approx(1200)]]


@pytest.mark.parametrize(
    ("total", "months"),
    [
        (0.3, {**dict.fromkeys(MONTHS, 0), "2026-01": 0.1, "2026-02": 0.2}),
        (1000, dict.fromkeys(MONTHS, 83.33)),
    ],
)
def test_months_within_rounding_of_the_total_are_accepted(total, months):
    values = _values(
        (INCOME, {"2026": total, **months}), read=[(INCOME, ["year:2026"])]
    )

    assert values == [[pytest.approx(sum(months.values()))]]


def test_months_seven_cents_from_the_total_are_refused():
    months = {**dict.fromkeys(MONTHS, 100), "2026-01": 100.07}
    household = _household((INCOME, {"2026": 1200, **months}))

    with pytest.raises(SituationParsingError, match="snap_earned_income"):
        COUNTRIES["us"].prepare_calculation(household, {})


def test_a_scanned_variable_may_have_months_and_a_year():
    axis = {
        "name": "snap_earned_income",
        "period": "2026",
        "min": 0,
        "max": 1200,
        "count": 2,
    }

    values = _values(
        (INCOME, {"2026": 600}),
        read=[(INCOME, ["2026-02"])],
        axes=[[axis]],
    )

    assert values == [[[0.0, 100.0]]]


@pytest.mark.parametrize(
    ("slot", "values", "reason"),
    [
        (WAGES, {"2026-01": 4000}, "calendar year"),
        (WAGES, {"2026-03": 4000}, "calendar year"),
        (WAGES, {"year:2025-10": 1000}, "calendar year"),
        (INCOME, {"year:2025-10": 1000}, "calendar month"),
        (WAGES, {"2026": True}, "true or false"),
        (WAGES, {"2026": 1e40}, "too large"),
        (VEHICLES, {"2026": 2.5}, "whole number"),
        (INCOME, {"2026-01": 100, "month:2026-01": 200}, "`month:2026-01`"),
        (WAGES, {"year:2025-10": None}, "calendar year"),
    ],
)
def test_input_refused_later_still_calculates_with_a_warning(slot, values, reason):
    [warning] = _warnings((slot, values))

    assert ".".join(("household", *slot)) in warning
    assert reason in warning
    assert LATER in warning


@pytest.mark.parametrize(
    ("slot", "values"),
    [
        (WAGES, {"2026": 1000, "year:2027": 1000}),
        (WAGES, {"2026": "Infinity"}),
        (INCOME, {"2026-01": 100, "month:2026-01": "100"}),
        (INCOME, {"2026": 1200, "2026-01": 100, "year:2025-10": None}),
        (VEHICLES, {"2026": 2.0}),
    ],
)
def test_input_a_later_release_keeps_does_not_warn(slot, values):
    assert _warnings((slot, values)) == ()


def test_the_household_given_is_unchanged_and_echoed():
    household = _household((INCOME, {"year:2026": "1200", "2026-1": 100}))
    given = copy.deepcopy(household)

    result = COUNTRIES["us"].calculate(household, {})

    assert household == given
    assert result.household == given


def test_a_result_that_is_not_a_number_is_written_as_text():
    [[value]] = _values((WAGES, {"2026": 1e40}), read=[(WAGES, ["year:2026"])])

    assert value in ("NaN", "Infinity")


def test_an_output_calculated_after_another_needs_no_order(monkeypatch):
    household = _household((("people", "adult", "is_adult"), {"2026": None}))
    prepared = COUNTRIES["us"].prepare_calculation(household, {})
    is_adult = prepared.system.get_variable("is_adult")
    monkeypatch.setattr(is_adult, "requires_computation_after", "is_child")

    result = COUNTRIES["us"].calculate(household, {}, prepared=prepared)

    assert result.household["people"]["adult"]["is_adult"] == {"2026": True}
