import json
from collections import Counter
from copy import copy
from datetime import date, datetime
from importlib.metadata import distribution
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from policyengine.countries.uk.regions import (
    area_regions_routed_to_local_release,
    build_uk_region_registry,
    uk_region_registry,
)
from policyengine_core.model_api import Enum
from policyengine_core.parameters import ParameterNode

from policyengine_api.country import (
    COUNTRIES,
    PolicyEngineCountry,
    _list_moved_inputs,
    _serialize_axis_result,
    get_requested_computations,
)
from policyengine_api.data import uk_regions as public_api_uk_regions
from policyengine_api.economy_years import ECONOMY_YEARS, UK_ECONOMY_YEARS
from policyengine_api.services.economic_impact_request import EconomicImpactRequest
from policyengine_api.services.economy_service import EconomyService
from policyengine_api.services.policy_parameter_service import PolicyParameterService

RECORDED_UK_REGION_OPTIONS_PATH = (
    Path(__file__).parents[1] / "data" / "uk_economy_region_options.json"
)
UK_AREA_TYPES = ("constituency", "local_authority")


class _InstalledWheelStandIn:
    """Stands in for an installed wheel whose files are under ``root``."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def locate_file(self, path: str) -> Path:
        return self.root / path


class TestCountryJsonSafety:
    def test__json_safe_serializes_dates(self):
        country = PolicyEngineCountry.__new__(PolicyEngineCountry)

        result = country._json_safe(
            {
                "release_date": date(2026, 5, 12),
                "nested": [datetime(2026, 5, 12, 8, 30, 45)],
            }
        )

        assert result == {
            "release_date": "2026-05-12",
            "nested": ["2026-05-12T08:30:45"],
        }


class TestCountryEntities:
    @staticmethod
    def _country(*entities):
        country = PolicyEngineCountry.__new__(PolicyEngineCountry)
        country.tax_benefit_system = SimpleNamespace(entities=list(entities))
        return country

    @staticmethod
    def _core_entity(key, plural, *, is_person, is_root=None):
        # is_root=None leaves the flag out, as policyengine-core before root
        # entities does.
        entity = SimpleNamespace(
            key=key, plural=plural, label=key, doc="", is_person=is_person
        )
        if is_root is not None:
            entity.is_root = is_root
        return entity

    def test__build_entities_describes_core_person_and_root_flags(self):
        # A root entity (policyengine-core's is_root), such as the UK firm
        # entity, is described with core's flags: a root, not a person.
        country = self._country(
            self._core_entity("person", "people", is_person=True, is_root=False),
            self._core_entity(
                "household", "households", is_person=False, is_root=False
            ),
            self._core_entity("firm", "firms", is_person=False, is_root=True),
        )

        entities = country.build_entities()

        assert {
            key: (entity["is_person"], entity["is_root"])
            for key, entity in entities.items()
        } == {
            "person": (True, False),
            "household": (False, False),
            "firm": (False, True),
        }
        assert entities["firm"]["roles"] == {}

    def test__build_entities_describes_entities_without_a_root_flag_as_not_roots(
        self,
    ):
        country = self._country(
            self._core_entity("person", "people", is_person=True),
            self._core_entity("household", "households", is_person=False),
        )

        entities = country.build_entities()

        assert {key: entity["is_root"] for key, entity in entities.items()} == {
            "person": False,
            "household": False,
        }


class TestHouseholdCalculation:
    def test__calculate_does_not_enable_or_read_simulation_tracing(self, monkeypatch):
        class SimulationWithoutTracing:
            __slots__ = ()

            def calculate(self, variable_name, period, *, decode_enums=False):
                return np.array([40])

            def get_population(self, entity_plural):
                return SimpleNamespace(get_index=lambda _entity_id: 0)

        variable = SimpleNamespace(value_type=int)
        system = SimpleNamespace(
            variables={"age": variable},
            get_variable=lambda _variable_name: variable,
        )
        country = PolicyEngineCountry.__new__(PolicyEngineCountry)
        monkeypatch.setattr(
            country,
            "_create_simulation",
            lambda _household, _reform, **_kwargs: (SimulationWithoutTracing(), system),
        )

        result = country.calculate(
            {"people": {"you": {"age": {"2025": None}}}},
            None,
        )

        assert result.household["people"]["you"]["age"]["2025"] == 40

    @pytest.mark.parametrize(
        ("value_type", "calculated", "expected"),
        [
            # With decode_enums=True, core returns an enum result as its names.
            (Enum, np.array(["SECOND"]), "SECOND"),
            (str, np.array(["second"]), "second"),
        ],
        ids=["enum", "str"],
    )
    def test__calculate_returns_enum_names_and_plain_strings_without_axes(
        self,
        monkeypatch,
        value_type,
        calculated,
        expected,
    ):
        variable = SimpleNamespace(value_type=value_type)
        simulation = SimpleNamespace(
            calculate=lambda _variable_name, _period, *, decode_enums=False: calculated,
            get_population=lambda _entity_plural: SimpleNamespace(
                get_index=lambda _entity_id: 0
            ),
        )
        system = SimpleNamespace(
            variables={"example_category": variable},
            get_variable=lambda _variable_name: variable,
        )
        country = PolicyEngineCountry.__new__(PolicyEngineCountry)
        monkeypatch.setattr(
            country,
            "_create_simulation",
            lambda _household, _reform, **_kwargs: (simulation, system),
        )

        result = country.calculate(
            {"people": {"you": {"example_category": {"2025": None}}}},
            None,
        )

        value = result.household["people"]["you"]["example_category"]["2025"]
        assert value == expected
        assert type(value) is str

    @pytest.mark.parametrize("has_axes", [False, True], ids=["no_axes", "axes"])
    def test__calculate_reads_every_variable_with_decode_enums(
        self, monkeypatch, has_axes
    ):
        axis_point_count = 3 if has_axes else 1
        reads = []

        class SimulationRecordingReads:
            __slots__ = ()

            def calculate(self, variable_name, period, **keyword_arguments):
                reads.append((variable_name, keyword_arguments))
                return np.zeros(axis_point_count)

            def get_population(self, entity_plural):
                return SimpleNamespace(
                    get_index=lambda _entity_id: 0, count=axis_point_count
                )

        variable = SimpleNamespace(value_type=float)
        system = SimpleNamespace(
            variables={"age": variable, "employment_income": variable},
            get_variable=lambda _variable_name: variable,
        )
        country = PolicyEngineCountry.__new__(PolicyEngineCountry)
        monkeypatch.setattr(
            country,
            "_create_simulation",
            lambda _household, _reform, **_kwargs: (SimulationRecordingReads(), system),
        )
        household = {
            "people": {
                "you": {
                    "age": {"2025": None},
                    "employment_income": {"2025": None},
                }
            }
        }
        if has_axes:
            household["axes"] = [
                [
                    {
                        "name": "employment_income",
                        "period": "2025",
                        "min": 0,
                        "max": 40_000,
                        "count": axis_point_count,
                    }
                ]
            ]

        result = country.calculate(household, None)

        assert result.warnings == ()
        assert reads == [
            ("age", {"decode_enums": True}),
            ("employment_income", {"decode_enums": True}),
        ]

    def test__uk_enum_values_are_names_without_and_with_axes(self):
        """policyengine-uk's enum results are their member names, not null.

        policyengine-uk returns names for a read made outside a calculation, so
        decoding that result again failed and left the cell null.
        """
        without_axes = COUNTRIES["uk"].calculate(
            _uk_single_adult_household(tenure_type=None), None
        )
        with_axes = COUNTRIES["uk"].calculate(
            _with_employment_income_axis(_uk_single_adult_household(tenure_type=None)),
            None,
        )

        household_without_axes = without_axes.household["households"]["household"]
        household_with_axes = with_axes.household["households"]["household"]
        assert household_without_axes["tenure_type"]["2026"] == "RENT_PRIVATELY"
        assert household_with_axes["tenure_type"]["2026"] == ["RENT_PRIVATELY"] * 3
        assert with_axes.warnings == ()


def _uk_single_adult_household(*, tenure_type):
    """Return a UK household of one adult in 2026, with ``tenure_type`` as given."""
    return {
        "people": {
            "adult": {
                "age": {"2026": 30},
                "employment_income": {"2026": None},
            }
        },
        "benunits": {"benunit": {"members": ["adult"]}},
        "households": {
            "household": {
                "members": ["adult"],
                "tenure_type": {"2026": tenure_type},
            }
        },
    }


def _with_employment_income_axis(household):
    """Return ``household`` with an axis over employment income at three points."""
    return {
        **household,
        "axes": [
            [
                {
                    "name": "employment_income",
                    "period": "2026",
                    "min": 0,
                    "max": 60_000,
                    "count": 3,
                }
            ]
        ],
    }


class TestAxisResults:
    @pytest.mark.parametrize(
        ("value_type", "values", "expected"),
        [
            (float, [1.5, np.inf, -np.inf], [1.5, "Infinity", "-Infinity"]),
            (int, [1, 2, 3], [1, 2, 3]),
            (bool, [True, False, True], [True, False, True]),
            (str, ["first", "second", "third"], ["first", "second", "third"]),
        ],
    )
    def test__serialize_axis_result_preserves_value_type(
        self,
        value_type,
        values,
        expected,
    ):
        variable = SimpleNamespace(value_type=value_type)
        result = np.array(values)

        assert _serialize_axis_result(result, variable, 0, 1) == expected

    def test__serialize_axis_result_writes_enum_names_as_text(self):
        """An enum result, read with decode_enums=True, is already its names."""
        variable = SimpleNamespace(value_type=Enum)
        result = np.array(["FIRST", "SECOND", "FIRST"])

        assert _serialize_axis_result(result, variable, 0, 1) == [
            "FIRST",
            "SECOND",
            "FIRST",
        ]

    def test__uk_enum_code_outside_the_enum_is_unknown_with_axes(self):
        """A code outside the enum is "unknown" at each point, as core names it."""
        household = _with_employment_income_axis(
            _uk_single_adult_household(tenure_type=99)
        )

        result = COUNTRIES["uk"].calculate(household, None)

        household_values = result.household["households"]["household"]
        assert household_values["tenure_type"]["2026"] == ["unknown"] * 3
        assert result.warnings == ()

    def test__axes_request_includes_provided_values_and_excludes_metadata(self):
        household = {
            "people": {
                "you": {
                    "age": {"2025": 40},
                    "employment_income": {"2025": None},
                    "unlisted": {"2025": None},
                }
            },
            "households": {"household": {"members": ["you"]}},
            "axes": [
                [
                    {
                        "name": "employment_income",
                        "period": "2025",
                        "min": 0,
                        "max": 40_000,
                        "count": 5,
                    }
                ]
            ],
        }

        computations = get_requested_computations(
            household,
            include_provided_values=True,
            variable_names={"age", "employment_income"},
        )

        assert set(computations) == {
            ("people", "you", "age", "2025"),
            ("people", "you", "employment_income", "2025"),
        }

    def test__ordinary_request_only_includes_null_values(self):
        household = {
            "people": {
                "you": {
                    "age": {"2025": 40},
                    "employment_income": {"2025": None},
                }
            }
        }

        assert get_requested_computations(household) == [
            ("people", "you", "employment_income", "2025")
        ]

    @pytest.mark.parametrize("name", ["Ann/Bo", ""])
    def test__any_person_name_is_kept(self, name):
        household = {"people": {name: {"income_tax": {"2026": None, "2025": None}}}}

        assert get_requested_computations(household) == [
            ("people", name, "income_tax", "2026"),
            ("people", name, "income_tax", "2025"),
        ]

    def test__axis_calculation_error_returns_null_array_and_warning(self, monkeypatch):
        class BrokenSimulation:
            __slots__ = ()

            def calculate(self, variable_name, period, *, decode_enums=False):
                msg = "calculation failed"
                raise RuntimeError(msg)

            def get_population(self, entity_plural):
                return SimpleNamespace(count=5)

        variable = SimpleNamespace(value_type=float)
        system = SimpleNamespace(
            variables={"employment_income": variable},
            get_variable=lambda _variable_name: variable,
        )
        country = PolicyEngineCountry.__new__(PolicyEngineCountry)
        monkeypatch.setattr(
            country,
            "_create_simulation",
            lambda _household, _reform, **_kwargs: (BrokenSimulation(), system),
        )
        household = {
            "people": {"you": {"employment_income": {"2025": None}}},
            "axes": [
                [
                    {
                        "name": "employment_income",
                        "period": "2025",
                        "min": 0,
                        "max": 40_000,
                        "count": 5,
                    }
                ]
            ],
        }

        result = country.calculate(household, None)

        assert (
            result.household["people"]["you"]["employment_income"]["2025"] == [None] * 5
        )
        assert result.warnings == (
            "Unable to calculate employment_income for you in 2025; "
            "returned 5 null axis values: calculation failed",
        )


UK_DATASET_DATA_YEAR = 2024


@pytest.mark.parametrize("country_id", ["us", "uk"])
def test__metadata_offers_the_countrys_economy_years_in_their_order(country_id):
    """The US years newest first, the UK years oldest first."""
    assert COUNTRIES[country_id].metadata["economy_options"]["time_period"] == [
        {"name": year, "label": str(year)} for year in ECONOMY_YEARS[country_id]
    ]


def uk_model_projected_years(data_year):
    """Return the years policyengine-uk's own projection gives a dataset.

    Projects a three-household dataset of ``data_year`` with the installed
    model, as the simulation service's model projects the UK dataset.
    """
    from policyengine_uk.data.dataset_schema import UKSingleYearDataset
    from policyengine_uk.data.economic_assumptions import extend_single_year_dataset
    from policyengine_uk.system import system

    household_ids = np.arange(1, 4)
    dataset = UKSingleYearDataset(
        person=pd.DataFrame(
            {
                "person_id": household_ids,
                "person_benunit_id": household_ids,
                "person_household_id": household_ids,
                "age": [45, 30, 70],
            }
        ),
        benunit=pd.DataFrame({"benunit_id": household_ids}),
        household=pd.DataFrame(
            {
                "household_id": household_ids,
                "household_weight": [2.0, 3.0, 5.0],
                "region": "LONDON",
                "tenure_type": "OWNED_OUTRIGHT",
                "rent": 0.0,
                "council_tax": 0.0,
            }
        ),
        fiscal_year=data_year,
    )
    projected = extend_single_year_dataset(dataset, system.parameters)
    return sorted(int(year) for year in projected.years)


class TestUKCountryMetadata:
    """Tests for UK country metadata, specifically its region options."""

    @pytest.fixture
    def uk_country(self):
        return COUNTRIES["uk"]

    @pytest.fixture
    def uk_regions(self, uk_country):
        return uk_country.metadata["economy_options"]["region"]

    def test__uk_years_are_years_the_model_projects(self, uk_country):
        """Every UK year offered is one the installed policyengine-uk projects to.

        The simulation service refuses any other year (DATASET_YEAR_UNAVAILABLE).
        The years are a constant (``UK_ECONOMY_YEARS``), so this fails when a
        policyengine-uk update projects its data to fewer years.
        """
        years = [
            period["name"]
            for period in uk_country.metadata["economy_options"]["time_period"]
        ]
        projected_years = uk_model_projected_years(UK_DATASET_DATA_YEAR)

        assert years == list(UK_ECONOMY_YEARS)
        assert set(years) <= set(projected_years)

    def test__uk_metadata_contains_local_authorities(self, uk_regions):
        """Verify that local authorities are included in UK region options."""
        local_authority_regions = [
            r for r in uk_regions if r.get("type") == "local_authority"
        ]
        assert len(local_authority_regions) > 0

    def test__uk_has_361_local_authorities(self, uk_regions):
        """Verify the correct number of local authorities are loaded."""
        local_authority_regions = [
            r for r in uk_regions if r.get("type") == "local_authority"
        ]
        assert len(local_authority_regions) == 361

    def test__ards_and_north_down_is_offered(self, uk_regions):
        """The 11th Northern Ireland district (N09000011) is a selectable region."""
        assert {
            "name": "local_authority/Ards and North Down",
            "label": "Ards and North Down",
            "type": "local_authority",
        } in uk_regions

    def test__area_regions_equal_the_policyengine_registry(self, uk_regions):
        """The constituency and local-authority options are .py's registry areas.

        Each option's name is ``<type>/<label>`` and its label is the registry
        label, with each type's areas sorted by label. The simulation API
        resolves ``<type>/<label>`` to the registry code with that label.
        """
        registry = build_uk_region_registry(
            include_constituencies=True, include_local_authorities=True
        )
        registry_areas = [
            {"name": f"{area_type}/{label}", "label": label, "type": area_type}
            for area_type in UK_AREA_TYPES
            for label in sorted(
                region.label for region in registry.get_by_type(area_type)
            )
        ]

        offered_areas = [
            region for region in uk_regions if region["type"] in UK_AREA_TYPES
        ]

        assert len(offered_areas) == 650 + 361
        assert offered_areas == registry_areas

    def test__area_regions_follow_the_installed_policyengine_area_lists(
        self, uk_country, monkeypatch, tmp_path, request
    ):
        """The area options come from the area lists in the installed .py wheel.

        A stand-in wheel lists two areas of each type, out of name order. The
        options offer exactly those areas, sorted by name.
        """
        area_list_directory = tmp_path / "policyengine" / "data" / "uk_geography"
        area_list_directory.mkdir(parents=True)
        (area_list_directory / "constituencies_2024.csv").write_text(
            "code,name,x,y\n"
            "E14999998,Zeta Test Constituency,1,2\n"
            "E14999999,Alpha Test Constituency,3,4\n",
            encoding="utf-8",
        )
        (area_list_directory / "local_authorities_2023.csv").write_text(
            "code,name,x,y\n"
            "E06999998,Zeta Test Authority,1,2\n"
            'E06999999,"Alpha Test Authority, City of",3,4\n',
            encoding="utf-8",
        )
        monkeypatch.setattr(
            "policyengine_api.data.uk_regions.distribution",
            lambda name: (
                _InstalledWheelStandIn(tmp_path)
                if name == "policyengine"
                else distribution(name)
            ),
        )
        # uk_areas reads each list once per process: forget what other tests
        # read, and forget the stand-in's lists once this test ends.
        public_api_uk_regions.uk_areas.cache_clear()
        request.addfinalizer(public_api_uk_regions.uk_areas.cache_clear)

        area_options = [
            region
            for region in uk_country.build_microsimulation_options()["region"]
            if region["type"] in UK_AREA_TYPES
        ]

        assert area_options == [
            {
                "name": "constituency/Alpha Test Constituency",
                "label": "Alpha Test Constituency",
                "type": "constituency",
            },
            {
                "name": "constituency/Zeta Test Constituency",
                "label": "Zeta Test Constituency",
                "type": "constituency",
            },
            {
                "name": "local_authority/Alpha Test Authority, City of",
                "label": "Alpha Test Authority, City of",
                "type": "local_authority",
            },
            {
                "name": "local_authority/Zeta Test Authority",
                "label": "Zeta Test Authority",
                "type": "local_authority",
            },
        ]

    def test__local_authority_regions_have_correct_name_format(self, uk_regions):
        """Verify local authority region names have the correct prefix."""
        local_authority_regions = [
            r for r in uk_regions if r.get("type") == "local_authority"
        ]
        for region in local_authority_regions:
            assert region["name"].startswith("local_authority/")

    def test__local_authority_regions_have_labels(self, uk_regions):
        """Verify all local authority regions have labels."""
        local_authority_regions = [
            r for r in uk_regions if r.get("type") == "local_authority"
        ]
        for region in local_authority_regions:
            assert "label" in region
            assert len(region["label"]) > 0

    def test__local_authority_regions_have_type_field(self, uk_regions):
        """Verify all local authority regions have type field set correctly."""
        local_authority_regions = [
            r for r in uk_regions if r.get("type") == "local_authority"
        ]
        for region in local_authority_regions:
            assert region["type"] == "local_authority"

    def test__specific_local_authorities_present(self, uk_regions):
        """Verify specific local authorities are present in metadata."""
        local_authority_names = [
            r["name"] for r in uk_regions if r.get("type") == "local_authority"
        ]
        # Check some well-known local authorities
        assert "local_authority/Hartlepool" in local_authority_names
        assert "local_authority/Middlesbrough" in local_authority_names
        assert "local_authority/Leicester" in local_authority_names

    def test__uk_still_has_constituencies(self, uk_regions):
        """Verify constituencies are still present after adding local authorities."""
        constituency_regions = [
            r for r in uk_regions if r.get("type") == "constituency"
        ]
        assert len(constituency_regions) == 650

    def test__economy_requests_accept_every_offered_region(self, uk_regions):
        """An economy request may use any region the UK metadata offers.

        Each offered name passes the economy service's check against .py's UK
        region registry, which applies the simulation service's normalisation.
        """
        service = EconomyService()
        refused_regions = []
        for offered_region in uk_regions:
            request = EconomicImpactRequest(
                country_id="uk",
                policy_id=1,
                baseline_policy_id=1,
                region=offered_region["name"],
                dataset="default",
                options={},
                api_version="test",
            )
            try:
                service._validate_uk_region(request)
            except ValueError:
                refused_regions.append(offered_region["name"])

        assert len(uk_regions) == 1016
        assert refused_regions == []

    def test__the_region_check_follows_the_same_release_kind_as_policyengine(self):
        """Area regions resolve exactly when .py's default registry lists them.

        Both read regional_release_kind from the installed bundle manifest.
        """
        registry_lists_areas = all(
            uk_region_registry.get_by_type(region_type)
            for region_type in ("constituency", "local_authority")
        )

        assert public_api_uk_regions.area_regions_resolve() == (
            area_regions_routed_to_local_release()
        )
        assert public_api_uk_regions.area_regions_resolve() == registry_lists_areas

    def test__the_region_check_accepts_the_policyengine_countries(self):
        """The countries the check accepts are .py's registry countries."""
        registry = build_uk_region_registry(
            include_constituencies=False, include_local_authorities=False
        )

        assert public_api_uk_regions.uk_country_codes() == tuple(
            country.code for country in registry.get_by_type("country")
        )

    def test__uk_has_all_region_types(self, uk_regions):
        """Verify all expected region types are present."""
        types = {r.get("type") for r in uk_regions}
        assert "national" in types
        assert "country" in types
        assert "constituency" in types
        assert "local_authority" in types

    def test__uk_metadata_is_json_serializable(self, uk_country):
        """Verify metadata does not leak filesystem paths or other non-JSON values."""
        json.dumps(uk_country.metadata)

    def test__region_options_equal_the_recorded_list(self, uk_regions):
        """The region options equal the recorded list, entry by entry, in order.

        The recording holds the national entry, the four countries, the 650
        constituencies and the 361 local authorities, each with its name,
        label and type. A change to the packaged area lists, or to how they
        are read, must leave the offered regions as recorded.
        """
        recorded_regions = json.loads(
            RECORDED_UK_REGION_OPTIONS_PATH.read_text(encoding="utf-8")
        )

        assert Counter(region["type"] for region in recorded_regions) == {
            "national": 1,
            "country": 4,
            "constituency": 650,
            "local_authority": 361,
        }
        assert uk_regions == recorded_regions


class TestSimulationCompatibility:
    def test__create_simulation_uses_legacy_tax_benefit_system_signature(self):
        class LegacySimulation:
            def __init__(self, *, tax_benefit_system, situation):
                self.tax_benefit_system = tax_benefit_system
                self.situation = situation

        country = PolicyEngineCountry.__new__(PolicyEngineCountry)
        country.country_package = SimpleNamespace(Simulation=LegacySimulation)
        country.tax_benefit_system = SimpleNamespace(variables={}, entities=[])

        simulation, system = country._create_simulation(
            {"households": {"household": {}}},
            None,
        )

        assert system is country.tax_benefit_system
        assert simulation.tax_benefit_system is country.tax_benefit_system
        assert simulation.situation == {"households": {"household": {}}}

    def test__create_simulation_uses_reform_signature_when_system_arg_is_unsupported(
        self,
    ):
        class ModernSimulation:
            def __init__(self, *, situation, reform=None):
                self.situation = situation
                self.reform = reform
                self.tax_benefit_system = "modern-system"

        country = PolicyEngineCountry.__new__(PolicyEngineCountry)
        country.country_package = SimpleNamespace(Simulation=ModernSimulation)
        country.tax_benefit_system = SimpleNamespace(variables={}, entities=[])

        simulation, system = country._create_simulation(
            {"households": {"household": {}}},
            None,
        )

        assert system == "modern-system"
        assert simulation.tax_benefit_system == "modern-system"
        assert simulation.reform is None
        assert simulation.situation == {"households": {"household": {}}}


def test_loaded_model_parameter_names_are_its_leaf_parameters() -> None:
    names = COUNTRIES["us"].parameter_names

    assert "gov.dol.minimum_wage" in names
    assert "gov.irs.credits.ctc.amount.base[0].amount" in names
    # A node holds parameters but is not one a policy can set.
    assert "gov.irs.credits.ctc.amount" not in names
    # Renamed to SURVIVING_SPOUSE in a later policyengine-us release.
    assert "gov.irs.income.bracket.thresholds.1.WIDOW" not in names


def test_policy_parameter_service_checks_against_the_loaded_model() -> None:
    missing = PolicyParameterService().missing_parameters(
        "us",
        {
            "gov.dol.minimum_wage": {"2026-01-01.2100-12-31": 9},
            "gov.irs.income.bracket.thresholds.1.WIDOW": {"2026": 0},
        },
    )

    assert missing == ["gov.irs.income.bracket.thresholds.1.WIDOW"]


class _SimulationMovingPay:
    """Moves pay to another input after listing the inputs, as the US model does."""

    tax_benefit_system = SimpleNamespace(
        variables={
            name: SimpleNamespace(value_type=float)
            for name in ("age", "pay", "pay_before_change", "marginal_tax_rate")
        },
        entities=[],
        parameters=ParameterNode(
            data={"rate": {"values": {"2020-01-01": {"value": 0.2}}}}
        ),
    )
    tax_benefit_system.get_variable = tax_benefit_system.variables.get
    tax_benefit_system.clone = lambda: _SimulationMovingPay.tax_benefit_system

    def __init__(self, *, situation, reform=None):
        person = situation["people"]["you"]
        axis = situation["axes"][0][0] if "axes" in situation else None
        pay = (
            np.linspace(axis["min"], axis["max"], axis["count"])
            if axis
            else np.array([person["pay"]["2026"]])
        )
        self.rate = reform["rate"]["2026-01-01.2100-12-31"] if reform else 0.2
        self.inputs = {"age": np.full(len(pay), person["age"]["2026"]), "pay": pay}
        self.input_variables = list(self.inputs)
        self.early_branch = copy(self)
        self.inputs = {"age": self.inputs["age"], "pay_before_change": pay}

    def get_input_variables(self, *, include_computed_variables):
        return list(self.input_variables if include_computed_variables else self.inputs)

    def get_population(self, _plural):
        return SimpleNamespace(get_index=lambda _entity_id: 0)

    def calculate(self, name, _period, *, decode_enums):
        if name != "marginal_tax_rate":
            return self.inputs.get(name, self.inputs["pay_before_change"])
        # The rate is worked out in a branch that keeps only the listed inputs.
        branch = copy(self)
        kept = {
            name: value
            for name, value in branch.inputs.items()
            if name in branch.input_variables
        }
        pay = kept.get("pay_before_change", np.zeros(len(self.inputs["age"])))
        return np.where(pay > 10_000, self.rate, 0.0)


def _calculate_moving_pay(household, reform=None):
    """Calculate without filling in blanks, as a request to /calculate does."""
    country = PolicyEngineCountry.__new__(PolicyEngineCountry)
    country.country_package = SimpleNamespace(Simulation=_SimulationMovingPay)
    country.tax_benefit_system = _SimulationMovingPay.tax_benefit_system
    prepared = country.prepare_calculation(household, reform)
    result = country.calculate(household, reform, prepared=prepared)
    rate = result.household["people"]["you"]["marginal_tax_rate"]["2026"]
    return prepared.simulation, rate


def _household_with_pay(pay):
    return {
        "people": {
            "you": {
                "age": {"2026": 40},
                "pay": {"2026": pay},
                "marginal_tax_rate": {"2026": None},
            }
        }
    }


def test_marginal_rate_counts_pay_that_the_model_moved():
    simulation, rate = _calculate_moving_pay(_household_with_pay(30_000))

    assert rate == 0.2
    # Every name stays in its place, and the moved input comes last.
    assert simulation.input_variables == ["age", "pay", "pay_before_change"]


def test_marginal_rate_on_a_chart_counts_pay_that_the_model_moved():
    axis = {"name": "pay", "period": "2026", "min": 0, "max": 30_000, "count": 3}
    simulation, rates = _calculate_moving_pay(
        {**_household_with_pay(None), "axes": [[axis]]}
    )

    assert rates == [0.0, 0.2, 0.2]
    assert simulation.input_variables == ["age", "pay", "pay_before_change"]


def test_marginal_rate_under_a_reform_counts_pay_that_the_model_moved():
    simulation, rate = _calculate_moving_pay(
        _household_with_pay(30_000), {"rate": {"2026-01-01.2100-12-31": 0.4}}
    )

    assert rate == 0.4
    assert copy(simulation).input_variables == ["age", "pay", "pay_before_change"]
    # A branch made before the move shares the old list, which stays as it was.
    assert simulation.early_branch.input_variables == ["age", "pay"]


def test_a_complete_input_list_is_left_alone():
    listed = ["pay", "age"]
    simulation = SimpleNamespace(
        input_variables=listed,
        get_input_variables=lambda *, include_computed_variables: ["age", "pay"],
    )

    _list_moved_inputs(simulation)

    assert simulation.input_variables is listed
    assert listed == ["pay", "age"]
