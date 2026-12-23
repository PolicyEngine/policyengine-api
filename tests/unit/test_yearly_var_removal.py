import copy
from types import SimpleNamespace

from policyengine_api.services.household_calculation_service import (
    add_yearly_variables,
)

TEST_YEAR = "2023"


def fake_country_metadata():
    return {
        "entities": {
            "person": {"plural": "people"},
            "household": {"plural": "households"},
        },
        "variables": {
            "age": {
                "definitionPeriod": "year",
                "entity": "person",
                "name": "age",
                "isInputVariable": True,
                "defaultValue": 0,
            },
            "employment_income": {
                "definitionPeriod": "year",
                "entity": "person",
                "name": "employment_income",
                "isInputVariable": True,
                "defaultValue": 0,
            },
            "household_net_income": {
                "definitionPeriod": "year",
                "entity": "household",
                "name": "household_net_income",
                "isInputVariable": False,
                "defaultValue": None,
            },
            "monthly_benefit": {
                "definitionPeriod": "month",
                "entity": "person",
                "name": "monthly_benefit",
                "isInputVariable": False,
                "defaultValue": None,
            },
            "person_id": {
                "definitionPeriod": "eternity",
                "entity": "person",
                "name": "person_id",
                "isInputVariable": True,
                "defaultValue": "",
            },
            "daily_value": {
                "definitionPeriod": "day",
                "entity": "person",
                "name": "daily_value",
                "isInputVariable": False,
                "defaultValue": None,
            },
        },
    }


def fake_countries():
    return SimpleNamespace(
        get=lambda _country_id: SimpleNamespace(metadata=fake_country_metadata())
    )


def test_add_yearly_variables_fills_missing_year_month_and_eternity_values():
    household = {
        "people": {
            "you": {
                "age": {TEST_YEAR: 40},
                "employment_income": {TEST_YEAR: 10_000},
            }
        },
        "households": {"your household": {"members": ["you"]}},
    }

    result = add_yearly_variables(
        copy.deepcopy(household), "test", countries=fake_countries()
    )

    assert result["people"]["you"]["employment_income"] == {TEST_YEAR: 10_000}
    assert result["people"]["you"]["monthly_benefit"] == {TEST_YEAR: None}
    assert result["people"]["you"]["person_id"] == {TEST_YEAR: ""}
    assert "daily_value" not in result["people"]["you"]
    assert result["households"]["your household"]["household_net_income"] == {
        TEST_YEAR: None
    }


def test_add_yearly_variables_ignores_entities_missing_from_household():
    household = {
        "people": {
            "you": {
                "age": {TEST_YEAR: 40},
            }
        }
    }

    result = add_yearly_variables(
        copy.deepcopy(household), "test", countries=fake_countries()
    )

    assert "households" not in result
    assert result["people"]["you"]["employment_income"] == {TEST_YEAR: 0}


def fake_country_metadata_with_a_reclaim_variable():
    metadata = fake_country_metadata()
    metadata["entities"]["benunit"] = {"plural": "benunits"}
    metadata["variables"]["uc_reclaim_earnings"] = {
        "definitionPeriod": "month",
        "entity": "benunit",
        "name": "uc_reclaim_earnings",
        "isInputVariable": False,
        "defaultValue": -1,
    }
    return metadata


def fake_countries_with_a_reclaim_variable():
    return SimpleNamespace(
        get=lambda _country_id: SimpleNamespace(
            metadata=fake_country_metadata_with_a_reclaim_variable()
        )
    )


def test_add_yearly_variables_leaves_out_variables_taken_for_one_month_only():
    household = {
        "people": {"you": {"age": {TEST_YEAR: 40}}},
        "benunits": {"your benefit unit": {"members": ["you"]}},
    }

    result = add_yearly_variables(
        copy.deepcopy(household),
        "test",
        countries=fake_countries_with_a_reclaim_variable(),
    )

    assert "uc_reclaim_earnings" not in result["benunits"]["your benefit unit"]
    assert result["people"]["you"]["monthly_benefit"] == {TEST_YEAR: None}


def test_add_yearly_variables_keeps_a_month_only_value_the_household_supplies():
    supplied_month = {f"{TEST_YEAR}-03": 1_200}
    household = {
        "people": {"you": {"age": {TEST_YEAR: 40}}},
        "benunits": {
            "your benefit unit": {
                "members": ["you"],
                "uc_reclaim_earnings": dict(supplied_month),
            }
        },
    }

    result = add_yearly_variables(
        copy.deepcopy(household),
        "test",
        countries=fake_countries_with_a_reclaim_variable(),
    )

    assert (
        result["benunits"]["your benefit unit"]["uc_reclaim_earnings"] == supplied_month
    )


def test_month_only_variables_are_policyengine_uks_reclaim_variables():
    """A reclaim variable policyengine-uk adds later fails here.

    Otherwise every full UK calculation would fail on it.
    """
    from policyengine_uk.utils.uc_reclaim import RECLAIM_VARIABLES

    from policyengine_api.services.household_calculation_service import (
        MONTH_ONLY_VARIABLES,
    )

    assert MONTH_ONLY_VARIABLES == RECLAIM_VARIABLES


def test_a_full_uk_household_creates_a_simulation():
    """policyengine-uk refuses a reclaim variable for a year, even as None."""
    from policyengine_api.country import COUNTRIES

    household = add_yearly_variables(
        {
            "people": {
                "you": {"age": {"2026": 40}, "employment_income": {"2026": 30_000}}
            },
            "benunits": {"your benefit unit": {"members": ["you"]}},
            "households": {"your household": {"members": ["you"]}},
        },
        "uk",
    )

    simulation, _system = COUNTRIES["uk"]._create_simulation(household, None)

    assert simulation.calculate("household_net_income", 2026).shape == (1,)
