"""Number inputs in a household must be numbers."""

import copy
import math
from datetime import date
from types import SimpleNamespace

import pytest
from policyengine_core.errors import SituationParsingError
from policyengine_core.model_api import Enum

from policyengine_api.country import COUNTRIES, PolicyEngineCountry
from policyengine_api.services.household_calculation_service import add_yearly_variables
from policyengine_api.utils.household_number_validation import (
    find_refused_stored_texts,
    find_refused_texts,
    find_unreadable_numbers,
    parse_number_text,
    read_number_inputs,
)
from policyengine_api.utils.input_validation import find_invalid_inputs

VALUE_TYPES = {
    "age": int,
    "income": float,
    "is_student": bool,
    "state": Enum,
    "county": str,
    "born": date,
}
METADATA = {
    "variables": {
        name: {
            "name": name,
            "entity": "household" if name in ("state", "county") else "person",
            "valueType": value_type.__name__,
        }
        for name, value_type in VALUE_TYPES.items()
    },
    "entities": {
        "person": {"key": "person", "plural": "people", "roles": {}},
        "household": {
            "key": "household",
            "plural": "households",
            "roles": {"member": {"plural": "members"}},
        },
    },
}
SYSTEM = SimpleNamespace(
    variables={
        name: SimpleNamespace(value_type=value_type)
        for name, value_type in VALUE_TYPES.items()
    },
    entities=[
        SimpleNamespace(key="person", plural="people"),
        SimpleNamespace(
            key="household",
            plural="households",
            roles=[SimpleNamespace(key="member", plural="members")],
        ),
    ],
)


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("1200", 1200),
        (" 12.5 ", 12.5),
        ("-3", -3),
        ("+4", 4),
        (".5", 0.5),
        ("5.", 5.0),
        ("1e3", 1000.0),
        ("Infinity", math.inf),
        ("-Infinity", -math.inf),
    ],
)
def test__parse_number_text__reads_one_written_number(text, number):
    assert parse_number_text(text) == number


@pytest.mark.parametrize(
    "text",
    [
        "",
        " ",
        "abc",
        "12 apples",
        "1,200",
        "1_000",
        "nan",
        "inf",
        "0x10",
        "1e999",
        "1200\n",
        "\u0661\u0662",
        "1" * 101,
    ],
)
def test__parse_number_text__refuses_other_text(text):
    assert parse_number_text(text) is None


HOUSEHOLD = {
    "people": {
        "abc": {
            "age": {"2026": 40, "2027": "41"},
            "income": "1200",
            "is_student": {"2026": True},
            "born": {"ETERNITY": "1986-01-01"},
        }
    },
    "households": {
        "home": {
            "members": ["abc"],
            "state": {"2026": "CA"},
            "county": {"2026": "Kings County"},
        }
    },
    "axes": [[{"name": "income", "min": 0, "max": 10, "count": 2, "period": "2026"}]],
}


def test__read_number_inputs__replaces_number_text_only():
    given = copy.deepcopy(HOUSEHOLD)

    result = read_number_inputs(given, SYSTEM)

    expected = copy.deepcopy(HOUSEHOLD)
    expected["people"]["abc"]["age"]["2027"] = 41
    expected["people"]["abc"]["income"] = 1200
    assert result == expected
    assert given == HOUSEHOLD


@pytest.mark.parametrize(
    "household",
    [
        {"people": {"you": {"income": {"2026": "abc"}}}},
        {"people": {"you": {"income": {"2025": 1, "2026": "abc"}}}},
        {"people": {"you": {"income": "abc"}}},
        {"people": {"you": {"income": {"2026": ["abc"]}}}},
        {"people": {"you": {"income": {"2026": {"2026-01": "abc"}}}}},
        # An entity's singular name holds one record.
        {"person": {"income": {"2026": "abc"}}},
        # Without entities, each key is a variable.
        {"income": {"2026": "abc"}},
        {"income": "abc"},
        # Names that say nothing about the type.
        {"people": {"you": {"unknown": {"2026": "abc"}}}},
        {"unknown": "abc"},
        {"people": {"you": {"members": ["abc"]}}},
        {"people": "abc"},
        # A person named after a variable that takes text.
        {"people": {"state": {"income": {"2026": "abc"}}}},
        {"people": {"you": {"income": {"state": "abc"}}}},
    ],
)
def test__read_number_inputs__refuses_text_wherever_it_is(household):
    with pytest.raises(SituationParsingError) as error:
        read_number_inputs(household, SYSTEM)
    assert "abc" not in str(error.value)


def test__read_number_inputs__names_a_period_as_it_was_given():
    household = {"people": {"you": {"income": {"2026": "abc"}}}}

    with pytest.raises(SituationParsingError) as error:
        read_number_inputs(household, SYSTEM)

    assert str(error.value) == str(
        {"people.you.income.2026": "Expected a number, not text."}
    )


def test__find_unreadable_numbers__says_where_each_one_is():
    household = copy.deepcopy(HOUSEHOLD)
    household["people"]["abc"]["age"]["2028"] = "forty"
    household["people"]["abc"]["income"] = "12 apples"

    errors = find_unreadable_numbers(household, METADATA)

    assert [error.to_dict() for error in errors] == [
        {
            "type": "household_value",
            "name": "age",
            "path": "household.people.abc.age.2028",
            "message": (
                "Value at `household.people.abc.age.2028` must be a number, "
                "but it is text."
            ),
        },
        {
            "type": "household_value",
            "name": "income",
            "path": "household.people.abc.income",
            "message": (
                "Value at `household.people.abc.income` must be a number, "
                "but it is text."
            ),
        },
    ]
    assert find_invalid_inputs(household, {}, METADATA) == errors


def test__find_unreadable_numbers__leaves_an_entity_that_is_not_an_object():
    """A person may share a variable's name; their record is no number."""
    assert find_unreadable_numbers({"people": {"age": "abc"}}, METADATA) == []


def test__find_refused_texts__names_each_text_the_model_does_not_take():
    household = {
        "people": {"you": {"income": "abc", "age": "40", "unknown": "abc"}},
        "households": {"home": {"members": ["you"], "state": {"2026-01": "CA"}}},
    }

    refused = find_refused_texts(household, SYSTEM)

    assert [text.path for text in refused] == [
        "household.people.you.income",
        "household.people.you.unknown",
    ]
    assert find_refused_texts(HOUSEHOLD, SYSTEM) == []


@pytest.mark.parametrize("record", ["abc", "12", ["abc"], [{"income": "abc"}]])
@pytest.mark.parametrize(
    ("household", "path"),
    [
        # A person may share a variable's name; their record is no number.
        (lambda record: {"people": {"age": record}}, ("people", "age")),
        (lambda record: {"people": record}, ("people",)),
        (lambda record: {"person": record}, ("person",)),
    ],
)
def test__text_in_place_of_a_record__must_be_an_object(household, path, record):
    given = household(record)

    refused = find_refused_texts(given, SYSTEM)

    where = ".".join(("household", *path))
    assert [text.message for text in refused] == [
        f"Value at `{where}` must be an object."
    ]
    with pytest.raises(SituationParsingError, match="Expected an object") as error:
        read_number_inputs(given, SYSTEM)
    assert "number" not in str(error.value)
    assert find_unreadable_numbers(given, METADATA) == []


@pytest.mark.parametrize("value", [None, 5, [5]])
def test__a_record_without_text__is_left_to_the_engine(value):
    for given in ({"people": {"you": value}}, {"people": value}, {"person": value}):
        assert read_number_inputs(given, SYSTEM) == given
        assert find_refused_texts(given, SYSTEM) == []


def test__find_refused_stored_texts__says_a_collection_must_be_a_list():
    refused = find_refused_stored_texts({"people": "abc"}, SYSTEM)

    assert [text.message for text in refused] == [
        "Value at `household.people` must be a list."
    ]


def test__find_refused_stored_texts__reads_a_stored_households_records():
    stored = {
        "spm": {"scenario": "baseline"},
        "people": [
            {
                "id": "person-1",
                "source_name": "Ana",
                "values": {"age": {"2026": 40}, "income": {"2026": "1200"}},
                "memberships": {"household": "household-1"},
            }
        ],
        "household": [
            {"id": "household-1", "values": {"state": {"2026": "CA"}}},
        ],
    }
    assert find_refused_stored_texts(stored, SYSTEM) == []

    stored["people"][0]["values"]["income"]["2027"] = "abc"
    stored["household"][0]["values"]["unknown"] = ["abc"]

    assert [text.path for text in find_refused_stored_texts(stored, SYSTEM)] == [
        "household.people.person-1.income.2027",
        "household.household.household-1.unknown.0",
    ]


def test__find_unreadable_numbers__accepts_a_readable_household():
    assert find_unreadable_numbers(HOUSEHOLD, METADATA) == []


@pytest.mark.parametrize("takes_system", [True, False])
def test__create_simulation__gives_the_model_numbers(takes_system):
    received = []

    class WithSystem:
        def __init__(self, tax_benefit_system=None, situation=None):
            received.append(situation)
            self.tax_benefit_system = tax_benefit_system

    class WithoutSystem:
        def __init__(self, situation=None):
            received.append(situation)
            self.tax_benefit_system = SYSTEM

    country = PolicyEngineCountry.__new__(PolicyEngineCountry)
    country.country_id = "ng"
    country.tax_benefit_system = SYSTEM
    country.country_package = SimpleNamespace(
        Simulation=WithSystem if takes_system else WithoutSystem
    )

    country._create_simulation({"people": {"you": {"income": {"2026": "12.5"}}}}, None)
    assert received == [{"people": {"you": {"income": {"2026": 12.5}}}}]

    with pytest.raises(SituationParsingError):
        country._create_simulation(
            {"people": {"you": {"income": {"2026": "abc"}}}}, None
        )
    assert len(received) == 1


@pytest.mark.parametrize("country_id", sorted(COUNTRIES))
def test__full_calculation_inputs_are_readable(country_id):
    """Check the model request and the defaults kept for the answer."""
    country = COUNTRIES[country_id]
    groups = {
        entity["plural"]: {"one": {"members": ["you"]}}
        for entity in country.metadata["entities"].values()
        if entity["plural"] != "people"
    }
    household, omitted = add_yearly_variables(
        {"people": {"you": {"age": {"2026": 40}}}, **groups}, country_id
    )

    assert find_unreadable_numbers(household, country.metadata) == []
    assert read_number_inputs(household, country.tax_benefit_system) == household
    for (plural, entity_id, name, period), default in omitted.items():
        assert name not in household[plural][entity_id]
        household[plural][entity_id][name] = {period: default}
    assert find_unreadable_numbers(household, country.metadata) == []
    assert read_number_inputs(household, country.tax_benefit_system) == household


@pytest.mark.parametrize(
    "value", ["person", "Earnings ($)", "3", 3, None, ["abc"], {"a": "abc"}]
)
def test__an_axis_field_the_engine_does_not_read__is_left_alone(value):
    axis = {"name": "income", "min": 0, "max": 9, "count": 2, "target": value}
    household = {"axes": [[axis]]}
    given = copy.deepcopy(household)

    assert read_number_inputs(household, SYSTEM) == given
    assert household == given
    assert find_refused_texts(household, SYSTEM) == []


@pytest.mark.parametrize("field", ["min", "max", "count", "index"])
def test__text_in_an_axis_number_field__must_write_a_number(field):
    axis = {"name": "income", "period": "2026", "min": 0, "max": 9, "count": 2}

    given = {"axes": [[axis | {field: "3"}]]}

    assert read_number_inputs(given, SYSTEM) == given
    for refused in ("abc", ["abc"], {"2026": "abc"}, [{"name": "abc"}]):
        with pytest.raises(SituationParsingError) as error:
            read_number_inputs({"axes": [[axis | {field: refused}]]}, SYSTEM)
        assert "abc" not in str(error.value)
