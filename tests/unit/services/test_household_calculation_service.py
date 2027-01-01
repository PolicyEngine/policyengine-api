from contextlib import contextmanager
from copy import deepcopy
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import MagicMock, Mock

import numpy as np
import pytest
from policyengine_core.model_api import Enum

from policyengine_api.constants import COUNTRY_PACKAGE_VERSIONS, POLICYENGINE_VERSION
from policyengine_api.country import PolicyEngineCountry
from policyengine_api.data.v1_models import (
    Household,
    Policy,
)
from policyengine_api.runtime_cache.core import CacheNamespace
from policyengine_api.runtime_cache.fake import InMemoryCacheBackend
from policyengine_api.runtime_cache.household_calculations import (
    CachedHouseholdCalculation,
    HouseholdCalculationCache,
    HouseholdCalculationIdentity,
)
from policyengine_api.services import household_calculation_service
from policyengine_api.services.household_calculation_service import (
    CalculationResult,
    HouseholdCalculationOptions,
    HouseholdCalculationService,
    HouseholdNotFoundError,
    InvalidHouseholdInputsError,
    PolicyNotFoundError,
    add_yearly_variables,
    get_household_year,
)
from tests.fixtures.spm import INSTALLED_SPM_SELECTION, household_result_fields

PACKAGE_ROOT = Path(__file__).parents[3] / "policyengine_api"


class TrackingSessionFactory:
    def __init__(self, factory):
        self.factory = factory
        self.active_scopes = 0

    @contextmanager
    def __call__(self):
        self.active_scopes += 1
        try:
            with self.factory() as session:
                yield session
        finally:
            self.active_scopes -= 1

    @contextmanager
    def begin(self):
        self.active_scopes += 1
        try:
            with self.factory.begin() as session:
                yield session
        finally:
            self.active_scopes -= 1


def _seed_inputs(factory):
    with factory.begin() as session:
        session.add_all(
            [
                Household(
                    id=1,
                    country_id="us",
                    label=None,
                    api_version=COUNTRY_PACKAGE_VERSIONS["us"],
                    household_json={"people": {"you": {}}},
                    household_hash="household-hash",
                ),
                Policy(
                    id=2,
                    country_id="us",
                    label=None,
                    api_version=COUNTRY_PACKAGE_VERSIONS["us"],
                    policy_json={},
                    policy_hash="policy-hash",
                ),
            ]
        )


def _cache() -> HouseholdCalculationCache:
    return HouseholdCalculationCache(
        InMemoryCacheBackend(),
        CacheNamespace("test", "api"),
    )


def _identity() -> HouseholdCalculationIdentity:
    return HouseholdCalculationIdentity(
        country_id="us",
        household_id=1,
        policy_id=2,
        household_hash="household-hash",
        policy_hash="policy-hash",
        country_package_version=COUNTRY_PACKAGE_VERSIONS["us"],
        policyengine_version=POLICYENGINE_VERSION,
        spm=INSTALLED_SPM_SELECTION,
    )


def test_household_route_and_country_do_not_manage_persistence():
    route_source = (PACKAGE_ROOT / "routes" / "household_routes.py").read_text(
        encoding="utf-8"
    )
    country_source = (PACKAGE_ROOT / "country.py").read_text(encoding="utf-8")
    assert "get_v1_session_factory" not in route_source
    assert "from sqlalchemy" not in route_source
    assert "select(" not in route_source
    assert "get_v1_session_factory" not in country_source


def test_calculate_household_preserves_calculation_warnings():
    household = {"people": {"you": {"employment_income": {"2026": None}}}}

    class Country:
        metadata: ClassVar[dict] = {
            "variables": {"employment_income": {"entity": "person"}},
            "entities": {"person": {"plural": "people", "roles": {}}},
            "parameters": {},
        }

        def calculate(self, household, policy, **_kwargs):
            return CalculationResult(
                household=household,
                warnings=("employment_income could not be calculated",),
                **household_result_fields(years=["2026"]),
            )

    service = HouseholdCalculationService(
        cache=_cache(),
        country_provider=lambda: {"us": Country()},
    )

    result = service.calculate_household("us", household, {})

    assert result.warnings == ("employment_income could not be calculated",)


def _full_calculation(
    monkeypatch, household, values, *, input_variables, reform_formulas=()
):
    """Use the country adapter with a record of each model read."""
    fields = {
        "age": (int, 0),
        "employment_income": (float, 0.0),
        "employment_income_before_lsr": (float, 0.0),
        "first_name": (str, None),
        "monthly_benefit": (float, -1),
        "monthly_hours": (int, 999),
        "savings": (float, 0),
        "state_credit": (float, 0),
        "limit": (float, float("inf")),
        "filing_status": (Enum, "SINGLE"),
        "is_student": (bool, False),
        "income_tax": (float, 0.0),
    }
    country = PolicyEngineCountry.__new__(PolicyEngineCountry)
    country.metadata = {
        "entities": {"person": {"plural": "people", "roles": {}}},
        "variables": {
            name: {
                "name": name,
                "entity": "person",
                "definitionPeriod": "month" if name.startswith("monthly") else "year",
                "valueType": kind.__name__,
                "defaultValue": default,
                "isInputVariable": name != "income_tax",
            }
            for name, (kind, default) in fields.items()
        },
    }
    calculated = {"income_tax", *reform_formulas}
    variables = {
        name: SimpleNamespace(
            value_type=kind,
            requires_computation_after=None,
            is_input_variable=Mock(return_value=name not in calculated),
        )
        for name, (kind, _) in fields.items()
    }
    system = SimpleNamespace(
        variables=variables, entities=[], get_variable=variables.__getitem__
    )
    reads = []

    def calculate(name, period, *, decode_enums):
        reads.append((name, period))
        return np.array(values[name])

    population = SimpleNamespace(
        count=len(values["income_tax"]), get_index=list(household["people"]).index
    )
    simulation = SimpleNamespace(
        get_input_variables=lambda *, include_computed_variables: (
            [] if include_computed_variables else input_variables
        ),
        calculate=calculate,
        get_known_periods=lambda _: ["2026-01"],
        get_array=lambda name, _: np.array(values[name]),
        get_population=lambda _: population,
    )
    build = Mock(return_value=(simulation, system))
    monkeypatch.setattr(country, "_create_simulation", build)
    service = HouseholdCalculationService(
        cache=_cache(), country_provider=lambda: {"uk": country}
    )
    result = service.calculate_household(
        "uk", household, {}, options=HouseholdCalculationOptions(add_missing=True)
    )
    return build.call_args.args[0], reads, result


def test_full_result_shows_carried_pay_after_calculating_the_tax(monkeypatch):
    person = {
        "age": {"2026": 40},
        "employment_income": {"2024": 30_000},
        "is_student": {"2026": False},
    }
    request, reads, result = _full_calculation(
        monkeypatch,
        {"people": {"you": person}},
        {
            "employment_income_before_lsr": [30_000.0],
            "first_name": ["Alex"],
            "income_tax": [2_500.5],
        },
        input_variables=["age", "employment_income", "employment_income_before_lsr"],
    )

    assert request["people"]["you"] == {
        **person,
        "first_name": {"2026": None},
        "income_tax": {"2026": None},
    }
    assert reads == [
        ("first_name", "2026"),
        ("income_tax", "2026"),
        ("employment_income_before_lsr", "2026"),
    ]
    answer = result.household["people"]["you"]
    assert answer["employment_income"] == {"2024": 30_000}
    assert answer["employment_income_before_lsr"] == {"2026": 30_000.0}
    assert answer["first_name"] == {"2026": "Alex"}
    assert answer["income_tax"] == {"2026": 2_500.5}
    assert answer["filing_status"] == {"2026": "SINGLE"}
    assert answer["monthly_benefit"] == {"2026": -1}
    assert type(answer["monthly_benefit"]["2026"]) is int
    assert answer["monthly_hours"] == {"2026": 999}
    assert answer["limit"] == {"2026": "Infinity"}
    assert answer["savings"] == {"2026": 0}
    assert result.warnings == ()


def test_one_persons_monthly_entry_leaves_the_other_persons_default(monkeypatch):
    people = {
        "you": {"age": {"2026": 40}, "savings": {"2026": 0}},
        "partner": {"age": {"2026": 38}, "monthly_benefit": {"2026-01": 100}},
    }
    request, reads, result = _full_calculation(
        monkeypatch,
        {"people": people},
        {
            "first_name": ["Alex", "Jo"],
            "income_tax": [500.0, 800.0],
            "monthly_benefit": [-1, 100],
        },
        input_variables=["age", "monthly_benefit"],
    )

    assert request["people"]["you"]["savings"] == {"2026": 0}
    assert "monthly_benefit" not in request["people"]["you"]
    assert ("monthly_benefit", "2026") not in reads
    assert result.household["people"]["you"]["monthly_benefit"] == {"2026": -1}
    assert result.household["people"]["partner"]["monthly_benefit"] == {"2026-01": 100}


def test_a_default_that_only_lost_digits_stays_the_default(monkeypatch):
    """Another home's yearly entry divides the whole array by twelve in 32 bits."""
    people = {
        "you": {"age": {"2026": 40}},
        "neighbor": {"age": {"2026": 38}, "monthly_benefit": {"2026": 1_200}},
    }
    _, reads, result = _full_calculation(
        monkeypatch,
        {"people": people},
        {
            "first_name": ["Alex", "Jo"],
            "income_tax": [500.0, 800.0],
            "monthly_benefit": [-0.9999999, 1_200],
        },
        input_variables=["age", "monthly_benefit"],
    )

    assert ("monthly_benefit", "2026") in reads
    assert result.household["people"]["you"]["monthly_benefit"] == {"2026": -1}


class _DateIn2026(date):
    """A ``date`` whose today is in 2026, the year the tests' households use."""

    @classmethod
    def today(cls):
        return cls(2026, 6, 1)


def test_a_grid_of_two_axes_returns_blank_inputs_for_every_point(monkeypatch):
    # No age is given for "you", so the household year is today's year.
    monkeypatch.setattr(household_calculation_service, "date", _DateIn2026)
    pay, age = (
        {"name": name, "period": "2026", "min": low, "max": high, "count": count}
        for name, low, high, count in (
            ("employment_income", 20_000, 30_000, 2),
            ("age", 40, 60, 3),
        )
    )
    _, _, result = _full_calculation(
        monkeypatch,
        {"people": {"you": {"savings": {"2026": 0}}}, "axes": [[pay], [age]]},
        {
            "age": [40, 40, 50, 50, 60, 60],
            "employment_income": [20_000.0, 30_000.0] * 3,
            "employment_income_before_lsr": [20_000.0, 30_000.0] * 3,
            "first_name": ["Alex"] * 6,
            "income_tax": [1_000.0, 2_500.5] * 3,
        },
        input_variables=["age", "employment_income", "employment_income_before_lsr"],
    )

    answer = result.household["people"]["you"]
    assert answer["employment_income_before_lsr"] == {"2026": [20_000.0, 30_000.0] * 3}
    assert answer["age"] == {"2026": [40, 40, 50, 50, 60, 60]}
    assert answer["monthly_hours"] == {"2026": [999] * 6}


def test_an_input_that_a_reform_gives_a_formula_shows_its_calculated_value(
    monkeypatch,
):
    _, reads, result = _full_calculation(
        monkeypatch,
        {"people": {"you": {"age": {"2026": 40}}}},
        {"first_name": ["Alex"], "income_tax": [500.0], "state_credit": [1_328.1]},
        input_variables=["age"],
        reform_formulas=["state_credit"],
    )

    # The model calculates the credit, so nobody set it as an input.
    assert reads == [
        ("first_name", "2026"),
        ("income_tax", "2026"),
        ("state_credit", "2026"),
    ]
    answer = result.household["people"]["you"]
    assert answer["state_credit"] == {"2026": 1_328.1}
    assert answer["savings"] == {"2026": 0}


def test_full_chart_returns_each_input_once_per_point(monkeypatch):
    axis = {
        "name": "employment_income",
        "period": "2026",
        "min": 20_000,
        "max": 30_000,
        "count": 2,
    }
    request, reads, result = _full_calculation(
        monkeypatch,
        {"people": {"you": {"age": {"2026": 40}}}, "axes": [[axis]]},
        {
            "age": [40, 40],
            "employment_income": [20_000.0, 30_000.0],
            "first_name": ["Alex", "Alex"],
            "monthly_benefit": [-1, -1],
            "monthly_hours": [80, 120],
            "limit": [5_000.0],
            "income_tax": [1_000.0, 2_500.5],
        },
        # The model knows about savings, but cannot return its value.
        input_variables=[
            "age",
            "employment_income",
            "monthly_benefit",
            "monthly_hours",
            "savings",
            "limit",
        ],
    )

    assert "employment_income" not in request["people"]["you"]
    answer = result.household["people"]["you"]
    assert answer["employment_income"] == {"2026": [20_000.0, 30_000.0]}
    assert answer["monthly_benefit"] == {"2026": [-1.0, -1.0]}
    assert type(answer["monthly_benefit"]["2026"][0]) is float
    assert ("monthly_benefit", "2026") not in reads
    assert answer["monthly_hours"] == {"2026": [80, 120]}
    assert answer["limit"] == {"2026": ["Infinity", "Infinity"]}
    assert answer["filing_status"] == {"2026": ["SINGLE", "SINGLE"]}
    assert answer["is_student"]["2026"][0] is False
    assert answer["is_student"]["2026"][1] is False
    assert ("savings", "2026") in reads
    assert answer["savings"] == {"2026": [0.0, 0.0]}
    assert result.warnings == ()


def test_parsed_country_calculation_is_reused_for_calculation():
    parsed_calculation = object()

    class Country:
        metadata: ClassVar[dict] = {
            "variables": {},
            "entities": {"person": {"plural": "people", "roles": {}}},
            "parameters": {},
        }

        def __init__(self):
            self.prepare = Mock(return_value=parsed_calculation)
            self.calculate = Mock(
                return_value=CalculationResult(
                    household={"people": {}},
                    **household_result_fields(years=[]),
                )
            )

        def prepare_calculation(self, household, policy, **_kwargs):
            return self.prepare(household, policy)

    country = Country()
    service = HouseholdCalculationService(
        cache=_cache(),
        country_provider=lambda: {"us": country},
    )
    prepared = service.prepare_household_calculation(
        "us",
        {"people": {}},
        {},
    )

    parsed = service.parse_prepared_household(prepared)
    result = service.calculate_prepared_household(parsed)

    country.prepare.assert_called_once_with({"people": {}}, {})
    country.calculate.assert_called_once_with(
        {"people": {}},
        {},
        spm=INSTALLED_SPM_SELECTION,
        spm_requested=False,
        prepared=parsed_calculation,
    )
    assert result.household == {"people": {}}


def test_successful_situation_parsing_accepts_calculation_before_stage_ends():
    accepted = Mock()

    class Country:
        metadata: ClassVar[dict] = {
            "variables": {},
            "entities": {"person": {"plural": "people", "roles": {}}},
            "parameters": {},
        }

        def prepare_calculation(self, household, policy, **_kwargs):
            return object()

    service = HouseholdCalculationService(
        cache=_cache(),
        country_provider=lambda: {"us": Country()},
    )
    prepared = service.prepare_household_calculation("us", {"people": {}}, {})

    parsed = service.parse_prepared_household(
        prepared,
        on_accepted=accepted,
    )

    assert parsed.country_calculation is not None
    accepted.assert_called_once_with()


def test_failed_situation_parsing_does_not_accept_calculation():
    accepted = Mock()

    class Country:
        metadata: ClassVar[dict] = {
            "variables": {},
            "entities": {"person": {"plural": "people", "roles": {}}},
            "parameters": {},
        }

        def prepare_calculation(self, household, policy, **_kwargs):
            msg = "invalid situation"
            raise RuntimeError(msg)

    service = HouseholdCalculationService(
        cache=_cache(),
        country_provider=lambda: {"us": Country()},
    )
    prepared = service.prepare_household_calculation("us", {"people": {}}, {})

    with pytest.raises(RuntimeError, match="invalid situation"):
        service.parse_prepared_household(
            prepared,
            on_accepted=accepted,
        )

    accepted.assert_not_called()


def test_calculation_closes_reads_before_compute_and_caches_atomic_results(
    orm_session_factory,
    monkeypatch,
):
    mock_logger = MagicMock()
    monkeypatch.setattr("policyengine_api.runtime_cache.core.logger", mock_logger)
    _seed_inputs(orm_session_factory)
    primary = TrackingSessionFactory(orm_session_factory)
    cache = _cache()

    class Country:
        metadata: ClassVar[dict] = {
            "variables": {},
            "entities": {"person": {"plural": "people", "roles": {}}},
        }

        def calculate(self, household, policy, **_kwargs):
            assert primary.active_scopes == 0
            return CalculationResult(
                household={"people": {"you": {"net_income": {"2026": 42}}}},
                warnings=("net_income could not be calculated",),
                **household_result_fields(years=["2026"]),
            )

    service = HouseholdCalculationService(
        primary_session_factory=primary,
        cache=cache,
        country_provider=lambda: {"us": Country()},
    )

    result = service.calculate_stored_household("us", 1, 2)

    assert result.household["people"]["you"]["net_income"]["2026"] == 42
    cached = cache.get(_identity())
    assert cached is not None
    assert cached.household == result.household
    assert cached.warnings == result.warnings == ("net_income could not be calculated",)
    assert "recompute" in {
        call.args[0]["cache_event"] for call in mock_logger.log_struct.call_args_list
    }


def test_missing_stored_household_is_not_accepted(orm_session_factory):
    accepted = Mock()
    service = HouseholdCalculationService(
        primary_session_factory=orm_session_factory,
        cache=_cache(),
    )

    with pytest.raises(HouseholdNotFoundError):
        service.calculate_stored_household(
            "us",
            1,
            2,
            on_accepted=accepted,
        )

    accepted.assert_not_called()


def test_missing_stored_policy_is_not_accepted(orm_session_factory):
    with orm_session_factory.begin() as session:
        session.add(
            Household(
                id=1,
                country_id="us",
                label=None,
                api_version=COUNTRY_PACKAGE_VERSIONS["us"],
                household_json={"people": {"you": {}}},
                household_hash="household-hash",
            )
        )
    accepted = Mock()
    service = HouseholdCalculationService(
        primary_session_factory=orm_session_factory,
        cache=_cache(),
    )

    with pytest.raises(PolicyNotFoundError):
        service.calculate_stored_household(
            "us",
            1,
            2,
            on_accepted=accepted,
        )

    accepted.assert_not_called()


def test_calculation_uses_local_cache_without_recomputing(orm_session_factory):
    _seed_inputs(orm_session_factory)
    calculated = {"people": {"you": {"net_income": {"2026": 42}}}}
    cache = _cache()
    cache.set(
        _identity(),
        CachedHouseholdCalculation(
            household=calculated,
            warnings=("net_income could not be calculated",),
            **household_result_fields(years=["2026"]),
        ),
    )
    country = SimpleNamespace(
        metadata={"variables": {}, "entities": {}},
        calculate=lambda *_: (_ for _ in ()).throw(
            AssertionError("cache hit should not calculate")
        ),
    )
    service = HouseholdCalculationService(
        primary_session_factory=orm_session_factory,
        cache=cache,
        country_provider=lambda: {"us": country},
    )
    accepted = Mock()

    result = service.calculate_stored_household(
        "us",
        1,
        2,
        on_accepted=accepted,
    )

    assert result.household == calculated
    assert result.warnings == ("net_income could not be calculated",)
    assert result.cached is True
    accepted.assert_called_once_with()


def test_failed_cache_write_does_not_invalidate_successful_calculation(
    orm_session_factory,
):
    _seed_inputs(orm_session_factory)
    country = SimpleNamespace(
        metadata={
            "variables": {},
            "entities": {"person": {"plural": "people", "roles": {}}},
        },
        calculate=lambda *_, **__: SimpleNamespace(
            household={"people": {"you": {}}},
            **household_result_fields(years=["2026"]),
        ),
    )

    class BrokenBackend(InMemoryCacheBackend):
        def set(self, *_args, **_kwargs):
            msg = "cache unavailable"
            raise OSError(msg)

    service = HouseholdCalculationService(
        primary_session_factory=orm_session_factory,
        cache=HouseholdCalculationCache(
            BrokenBackend(),
            CacheNamespace("test", "api"),
        ),
        country_provider=lambda: {"us": country},
    )

    result = service.calculate_stored_household("us", 1, 2)
    assert result.household == {"people": {"you": {}}}
    assert result.cached is False


@pytest.mark.parametrize("age", ["abc", ["abc"], 40, None, {}])
def test_an_age_without_periods_names_no_year(age):
    household = {"people": {"you": {"age": age}}}

    assert get_household_year(household) == get_household_year({})


def test_the_first_period_of_an_age_is_the_household_year():
    assert get_household_year({"people": {"you": {"age": {"2027": 40}}}}) == "2027"


@pytest.mark.parametrize(
    "household",
    [
        {"people": {"you": {"age": "abc"}}},
        {"people": {"you": {"age": ["abc"]}}},
        {"people": {"you": "abc"}},
        {"people": "abc"},
    ],
)
def test_adding_missing_variables_leaves_malformed_inputs_for_the_checks(household):
    given = deepcopy(household)

    add_yearly_variables(household, "us")

    you = household["people"]["you"] if isinstance(household["people"], dict) else None
    if isinstance(you, dict):
        assert you["age"] == given["people"]["you"]["age"]
    else:
        assert household == given


@pytest.mark.parametrize("age", ["abc", ["abc"]])
def test_text_for_an_age_is_an_input_error_when_adding_variables(age):
    service = HouseholdCalculationService(cache=_cache())

    with pytest.raises(InvalidHouseholdInputsError) as error:
        service.prepare_household_calculation(
            "us",
            {"people": {"you": {"age": age}}},
            {},
            options=HouseholdCalculationOptions(add_missing=True),
        )

    assert [invalid.name for invalid in error.value.invalid_inputs] == ["age"]


@pytest.mark.parametrize("age", ["abc", ["abc"]])
def test_text_for_an_age_in_a_stored_household_is_an_input_error(
    orm_session_factory, age
):
    _seed_inputs(orm_session_factory)
    with orm_session_factory.begin() as session:
        session.get(Household, 1).household_json = {"people": {"you": {"age": age}}}
    service = HouseholdCalculationService(
        primary_session_factory=orm_session_factory, cache=_cache()
    )

    with pytest.raises(InvalidHouseholdInputsError):
        service.calculate_stored_household("us", 1, 2)
