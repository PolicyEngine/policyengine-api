"""Loaded country tax-benefit systems, their metadata and household calculation."""

import importlib
import inspect
import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from functools import cached_property
from importlib.metadata import version as get_package_version
from operator import attrgetter
from pathlib import Path
from typing import Any, NamedTuple

from policyengine_core.model_api import Enum, Reform, Variable
from policyengine_core.parameters import (
    Parameter,
    ParameterNode,
    ParameterScale,
    ParameterScaleBracket,
    get_parameter,
)
from policyengine_core.periods import instant
from policyengine_core.populations import Population
from policyengine_core.simulations import Simulation
from policyengine_core.taxbenefitsystems import TaxBenefitSystem
from policyengine_core.types import ArrayLike

from policyengine_api import constants
from policyengine_api.constants import (
    UK_COUNTRY_REGIONS,
    get_bundle_default_dataset_option,
)
from policyengine_api.data.congressional_districts import (
    build_congressional_district_metadata,
)
from policyengine_api.data.uk_regions import uk_areas
from policyengine_api.economy_years import ECONOMY_YEARS
from policyengine_api.services.household_calculation_service import CalculationResult
from policyengine_api.spm import (
    SPM_INPUT_ERROR_CODES,
    calculation_spm_receipt,
    normalize_spm_selection,
    spm_error_detail,
    spm_metadata,
)
from policyengine_api.utils import get_safe_json
from policyengine_api.utils.get_current_law import get_current_law_policy_id
from policyengine_api.utils.household_number_validation import read_number_inputs
from policyengine_api.utils.household_policy_validation import (
    conversion_type,
    convert_reform_value,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PreparedCountryCalculation:
    """A parsed PolicyEngine situation ready for requested calculations."""

    simulation: Any
    system: TaxBenefitSystem
    household: dict
    requested_computations: list[tuple[str, str, str, str]]
    has_axes: bool
    spm_requested: bool


def _serialize_float(value: object) -> float | str:
    serialized = float(str(value))
    if serialized == float("inf"):
        return "Infinity"
    if serialized == float("-inf"):
        return "-Infinity"
    return serialized


def _serialize_axis_result(
    result: ArrayLike,
    variable: Variable,
    entity_index: int,
    count_entities: int,
) -> list[object]:
    """Return one entity's values of an axis result, one per axis point.

    ``result`` was read with ``decode_enums=True``, so an enum variable's values
    are already its member names, and are written as text.
    """
    entity_values: list[object] = (
        result.reshape((-1, count_entities)).T[entity_index].tolist()
    )

    if variable.value_type is float:
        return [_serialize_float(value) for value in entity_values]
    if variable.value_type in (str, Enum):
        return [str(value) for value in entity_values]
    return entity_values


class _HouseholdCell(NamedTuple):
    """One requested household value: an entity's variable in one period."""

    entity_plural: str
    entity_id: str
    variable_name: str
    period: str


def _serialize_result(
    prepared: PreparedCountryCalculation,
    cell: _HouseholdCell,
    population: Population,
    variable: Variable,
    result: ArrayLike,
) -> object:
    """Return one entity's value or its series of chart values."""
    if prepared.has_axes:
        entities = prepared.household[cell.entity_plural]
        return _serialize_axis_result(
            result, variable, list(entities).index(cell.entity_id), len(entities)
        )
    index = population.get_index(cell.entity_id)
    if variable.value_type is float:
        return _serialize_float(result[index])
    if variable.value_type in (str, Enum):
        return str(result[index])
    return result.tolist()[index]


def _record_calculation_failure(
    household: dict,
    calculation_warnings: list[str],
    cell: _HouseholdCell,
    *,
    axis_population: Population | None,
    error: Exception,
) -> None:
    """Record a household value that could not be calculated.

    ``axis_population`` is the cell's population when the household has axes:
    the cell then holds one null per axis point and a warning is added.
    Otherwise the cell is null and the failure is only logged.
    """
    entity_plural, entity_id, variable_name, period = cell
    if axis_population is not None:
        count_entities = len(household[entity_plural])
        axis_point_count = axis_population.count // count_entities
        household[entity_plural][entity_id][variable_name][period] = [
            None
        ] * axis_point_count
        warning = (
            f"Unable to calculate {variable_name} for {entity_id} in "
            f"{period}; returned {axis_point_count} null axis values: {error}"
        )
        calculation_warnings.append(warning)
        logger.warning("%s", warning)
        return

    household[entity_plural][entity_id][variable_name][period] = None
    logger.warning(
        "Unable to calculate %s for %s in %s: %s",
        variable_name,
        entity_id,
        period,
        error,
    )


def _list_moved_inputs(simulation: Simulation) -> None:
    """Add the inputs that the simulation holds but doesn't list.

    The US model moves pay to another input after core has listed the inputs.
    Marginal tax rates keep only listed inputs, so they would lose that pay.
    """
    listed = getattr(simulation, "input_variables", None)
    if listed is None:
        return
    known = set(listed)
    moved = [
        name
        for name in simulation.get_input_variables(include_computed_variables=False)
        if name not in known
    ]
    if moved:
        # A branch or a baseline can share the old list, so make a new one.
        simulation.input_variables = [*listed, *moved]


class PolicyEngineCountry:
    """A country package's tax-benefit system with its prebuilt metadata document."""

    def __init__(self, country_package_name: str, country_id: str) -> None:
        """Import the country package, build its tax-benefit system and its metadata."""
        self.country_package_name = country_package_name
        self.country_id = country_id
        self.country_package = importlib.import_module(country_package_name)
        self.tax_benefit_system: TaxBenefitSystem = (
            self.country_package.CountryTaxBenefitSystem()
        )
        self.build_metadata()

    @cached_property
    def parameter_names(self) -> frozenset[str]:
        """Return the path of every leaf parameter, the parameters a policy can set.

        Nodes (which hold parameters) and the scales and brackets above leaf
        parameters are left out, as the v2 catalog leaves them out.
        """
        return frozenset(
            parameter.name
            for parameter in self.tax_benefit_system.parameters.get_descendants()
            if isinstance(parameter, Parameter)
        )

    def build_metadata(self) -> None:
        """Build the JSON-safe metadata document served by the metadata endpoints."""
        self.metadata = self._json_safe(
            {
                "variables": self.build_variables(),
                "parameters": self.build_parameters(),
                "entities": self.build_entities(),
                "variableModules": self.tax_benefit_system.variable_module_metadata,
                "economy_options": self.build_microsimulation_options(),
                "current_law_id": get_current_law_policy_id(self.country_id),
                "basicInputs": self.tax_benefit_system.basic_inputs,
                "modelled_policies": self.tax_benefit_system.modelled_policies,
                "spm": spm_metadata(self.country_id),
                "version": get_package_version(
                    self.country_package_name.replace("_", "-")
                ),
            }
        )

    def _json_safe(
        self,
        value: object,
    ) -> Any:  # noqa: ANN401  # other values pass through, assumed JSON-safe
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, (date, datetime)):
            return value.isoformat()
        if isinstance(value, dict):
            return {
                key: self._json_safe(nested_value)
                for key, nested_value in value.items()
            }
        if isinstance(value, list):
            return [self._json_safe(nested_value) for nested_value in value]
        return value

    def build_microsimulation_options(self) -> dict:
        """Build the regions, time periods and datasets offered for economy runs."""
        # Shape: { region: [{ name: "uk", label: "the UK" }],
        #   time_period: [{ name: 2024, label: "2024", ... }] }
        # The years are each country's ECONOMY_YEARS, in their order.
        options = {}
        if self.country_id == "uk":
            region = [
                {"name": "uk", "label": "the UK", "type": "national"},
                *(
                    {"name": name, "label": label, "type": "country"}
                    for name, label in UK_COUNTRY_REGIONS
                ),
            ]
            # Constituencies, then local authorities, each sorted by name, from
            # the area lists .py builds its UK region registry from. The economy
            # region check reads the same cached lists.
            region.extend(
                {
                    "name": f"{area_type}/{area.name}",
                    "label": area.name,
                    "type": area_type,
                }
                for area_type in ("constituency", "local_authority")
                for area in sorted(uk_areas(area_type), key=attrgetter("name"))
            )
            time_period = [
                {"name": year, "label": str(year)} for year in ECONOMY_YEARS["uk"]
            ]
            datasets = [get_bundle_default_dataset_option("uk")]
            options["region"] = region
            options["time_period"] = time_period
            options["datasets"] = datasets
        elif self.country_id == "us":
            region = [
                {"name": "us", "label": "the US", "type": "national"},
                {"name": "state/al", "label": "Alabama", "type": "state"},
                {"name": "state/ak", "label": "Alaska", "type": "state"},
                {"name": "state/az", "label": "Arizona", "type": "state"},
                {"name": "state/ar", "label": "Arkansas", "type": "state"},
                {"name": "state/ca", "label": "California", "type": "state"},
                {"name": "state/co", "label": "Colorado", "type": "state"},
                {"name": "state/ct", "label": "Connecticut", "type": "state"},
                {"name": "state/de", "label": "Delaware", "type": "state"},
                {"name": "state/dc", "label": "District of Columbia", "type": "state"},
                {"name": "state/fl", "label": "Florida", "type": "state"},
                {"name": "state/ga", "label": "Georgia", "type": "state"},
                {"name": "state/hi", "label": "Hawaii", "type": "state"},
                {"name": "state/id", "label": "Idaho", "type": "state"},
                {"name": "state/il", "label": "Illinois", "type": "state"},
                {"name": "state/in", "label": "Indiana", "type": "state"},
                {"name": "state/ia", "label": "Iowa", "type": "state"},
                {"name": "state/ks", "label": "Kansas", "type": "state"},
                {"name": "state/ky", "label": "Kentucky", "type": "state"},
                {"name": "state/la", "label": "Louisiana", "type": "state"},
                {"name": "state/me", "label": "Maine", "type": "state"},
                {"name": "state/md", "label": "Maryland", "type": "state"},
                {"name": "state/ma", "label": "Massachusetts", "type": "state"},
                {"name": "state/mi", "label": "Michigan", "type": "state"},
                {"name": "state/mn", "label": "Minnesota", "type": "state"},
                {"name": "state/ms", "label": "Mississippi", "type": "state"},
                {"name": "state/mo", "label": "Missouri", "type": "state"},
                {"name": "state/mt", "label": "Montana", "type": "state"},
                {"name": "state/ne", "label": "Nebraska", "type": "state"},
                {"name": "state/nv", "label": "Nevada", "type": "state"},
                {"name": "state/nh", "label": "New Hampshire", "type": "state"},
                {"name": "state/nj", "label": "New Jersey", "type": "state"},
                {"name": "state/nm", "label": "New Mexico", "type": "state"},
                {"name": "state/ny", "label": "New York", "type": "state"},
                {"name": "state/nc", "label": "North Carolina", "type": "state"},
                {"name": "state/nd", "label": "North Dakota", "type": "state"},
                {"name": "state/oh", "label": "Ohio", "type": "state"},
                {"name": "state/ok", "label": "Oklahoma", "type": "state"},
                {"name": "state/or", "label": "Oregon", "type": "state"},
                {"name": "state/pa", "label": "Pennsylvania", "type": "state"},
                {"name": "state/ri", "label": "Rhode Island", "type": "state"},
                {"name": "state/sc", "label": "South Carolina", "type": "state"},
                {"name": "state/sd", "label": "South Dakota", "type": "state"},
                {"name": "state/tn", "label": "Tennessee", "type": "state"},
                {"name": "state/tx", "label": "Texas", "type": "state"},
                {"name": "state/ut", "label": "Utah", "type": "state"},
                {"name": "state/vt", "label": "Vermont", "type": "state"},
                {"name": "state/va", "label": "Virginia", "type": "state"},
                {"name": "state/wa", "label": "Washington", "type": "state"},
                {"name": "state/wv", "label": "West Virginia", "type": "state"},
                {"name": "state/wi", "label": "Wisconsin", "type": "state"},
                {"name": "state/wy", "label": "Wyoming", "type": "state"},
            ]
            # Add all 436 congressional districts (435 voting + DC)
            region.extend(build_congressional_district_metadata())
            time_period = [
                {"name": year, "label": str(year)} for year in ECONOMY_YEARS["us"]
            ]
            datasets = [get_bundle_default_dataset_option("us")]
            options["region"] = region
            options["time_period"] = time_period
            options["datasets"] = datasets
        return options

    def build_variables(self) -> dict:
        """Describe every variable by name; enum variables list their values."""
        variables = self.tax_benefit_system.variables
        variable_data = {}
        for variable_name, variable in variables.items():
            variable_data[variable_name] = {
                "documentation": variable.documentation,
                "entity": variable.entity.key,
                "valueType": variable.value_type.__name__,
                "definitionPeriod": variable.definition_period,
                "name": variable_name,
                "label": variable.label,
                "category": variable.category,
                "unit": variable.unit,
                "moduleName": variable.module_name,
                "indexInModule": variable.index_in_module,
                "isInputVariable": variable.is_input_variable(),
                "defaultValue": (
                    variable.default_value
                    if isinstance(variable.default_value, (int, float, bool))
                    else None
                ),
                "adds": variable.adds,
                "subtracts": variable.subtracts,
                "hidden_input": variable.hidden_input,
            }
            if variable.value_type.__name__ == "Enum":
                variable_data[variable_name]["possibleValues"] = [
                    {"value": value.name, "label": value.value}
                    for value in variable.possible_values
                ]
                variable_data[variable_name]["defaultValue"] = (
                    variable.default_value.name
                )
        return variable_data

    def build_parameters(self) -> dict:
        """Describe every parameter under ``gov``, with leaf parameters' values."""
        parameters = self.tax_benefit_system.parameters
        parameter_data = {}
        for parameter in parameters.get_descendants():
            if parameter.name[:3] != "gov":
                continue
            end_name = parameter.name.split(".")[-1]
            if isinstance(parameter, ParameterScale):
                parameter.propagate_units()
                parameter_data[parameter.name] = {
                    "type": "parameterNode",
                    "parameter": parameter.name,
                    "description": parameter.description,
                    "label": parameter.metadata.get(
                        "label", end_name.replace("_", " ")
                    ),
                }
            elif isinstance(parameter, ParameterScaleBracket):
                bracket_index = int(parameter.name[parameter.name.index("[") + 1 : -1])
                # Set the label to 'first bracket' for the first bracket, 'second
                # bracket' for the second, etc.
                bracket_label = f"bracket {bracket_index + 1}"
                parameter_data[parameter.name] = {
                    "type": "parameterNode",
                    "parameter": parameter.name,
                    "description": parameter.description,
                    "label": parameter.metadata.get("label", bracket_label),
                }
            elif isinstance(parameter, Parameter):
                parameter_data[parameter.name] = {
                    "type": "parameter",
                    "parameter": parameter.name,
                    "description": parameter.description,
                    "label": parameter.metadata.get(
                        "label", end_name.replace("_", " ")
                    ),
                    "unit": parameter.metadata.get("unit"),
                    "period": parameter.metadata.get("period"),
                    "values": {
                        value_at_instant.instant_str: get_safe_json(
                            value_at_instant.value
                        )
                        for value_at_instant in parameter.values_list
                    },
                    "economy": parameter.metadata.get("economy", True),
                    "household": parameter.metadata.get("household", True),
                }
            elif isinstance(parameters, ParameterNode):
                parameter_data[parameter.name] = {
                    "type": "parameterNode",
                    "parameter": parameter.name,
                    "description": parameter.description,
                    "label": parameter.metadata.get(
                        "label", end_name.replace("_", " ")
                    ),
                    "economy": parameter.metadata.get("economy", True),
                    "household": parameter.metadata.get("household", True),
                }
        return parameter_data

    def build_entities(self) -> dict:
        """Describe every entity by key, with its roles (empty when it has none).

        ``is_person`` and ``is_root`` are policyengine-core's own flags. A root
        entity, such as a population of firms, has no members and is neither
        the person entity nor a group. policyengine-core before root entities
        has no ``is_root`` flag, so its entities are described with ``false``.
        """
        data = {}
        for entity in self.tax_benefit_system.entities:
            entity_data = {
                "plural": entity.plural,
                "label": entity.label,
                "doc": entity.doc,
                "is_person": entity.is_person,
                "is_root": getattr(entity, "is_root", False),
                "key": entity.key,
            }
            if hasattr(entity, "roles"):
                entity_data["roles"] = {
                    role.key: {
                        "plural": role.plural,
                        "label": role.label,
                        "doc": role.doc,
                    }
                    for role in entity.roles
                }
            else:
                entity_data["roles"] = {}
            data[entity.key] = entity_data
        return data

    def calculate(
        self,
        household: dict,
        reform: dict | None,
        spm: dict | None = None,
        *,
        spm_requested: bool = False,
        prepared: PreparedCountryCalculation | None = None,
    ) -> CalculationResult:
        """Calculate requested variables, optionally under a chosen measurement.

        `spm_requested` says the measurement was chosen, by this request or by the
        household it replays, so a missing SPM primitive is a request error. An
        inherited bundle default was not chosen, and a variable that depends on it
        stays unavailable the way every other uncomputable variable does.
        """
        prepared = prepared or self.prepare_calculation(
            household,
            reform,
            spm=spm,
            spm_requested=spm_requested,
        )
        simulation = prepared.simulation
        system = prepared.system
        household = prepared.household
        has_axes = prepared.has_axes
        requested_computations = prepared.requested_computations
        spm_requested = prepared.spm_requested
        calculation_warnings: list[str] = []

        for (
            entity_plural,
            entity_id,
            variable_name,
            period,
        ) in requested_computations:
            population = simulation.get_population(entity_plural)
            try:
                variable = system.get_variable(variable_name)
                # Core returns an enum result as its member names, as
                # policyengine-uk already does for every read outside a formula.
                result = simulation.calculate(variable_name, period, decode_enums=True)

                household[entity_plural][entity_id][variable_name][period] = (
                    _serialize_result(
                        prepared,
                        _HouseholdCell(entity_plural, entity_id, variable_name, period),
                        population,
                        variable,
                        result,
                    )
                )
            except Exception as error:
                detail = spm_error_detail(error)
                # A chosen measurement reports its missing primitives. An
                # inherited one leaves its dependants unavailable — but only for
                # a missing primitive. A configuration failure says this build
                # cannot certify the measurement at all, which is never a null
                # cell in somebody's results.
                if detail is not None and (
                    spm_requested or detail["code"] not in SPM_INPUT_ERROR_CODES
                ):
                    raise
                _record_calculation_failure(
                    household,
                    calculation_warnings,
                    _HouseholdCell(entity_plural, entity_id, variable_name, period),
                    axis_population=population if has_axes else None,
                    error=error,
                )

        return CalculationResult(
            household=household,
            warnings=tuple(calculation_warnings),
            **calculation_spm_receipt(simulation),
        )

    def read_input(
        self, prepared: PreparedCountryCalculation, cell: tuple[str, str, str, str]
    ) -> object:
        """Read an input the model set, using the same format as calculated results."""
        plural, entity_id, name, period = cell
        simulation = prepared.simulation
        variable = self.metadata["variables"][name]
        default = variable["defaultValue"]
        if variable["definitionPeriod"] == "month" and default:
            # Another member's entry creates a whole array. Don't add up
            # twelve untouched defaults for this member in a yearly read.
            entities = prepared.household[plural]
            index = list(entities).index(entity_id)
            if not any(
                value != default
                for known in simulation.get_known_periods(name)
                for value in simulation.get_array(name, known)[index :: len(entities)]
            ):
                return None
        result = simulation.calculate(name, period, decode_enums=True)
        return _serialize_result(
            prepared,
            _HouseholdCell(*cell),
            simulation.get_population(plural),
            prepared.system.get_variable(name),
            result,
        )

    def prepare_calculation(
        self,
        household: dict,
        reform: dict | None,
        spm: dict | None = None,
        *,
        spm_requested: bool = False,
    ) -> PreparedCountryCalculation:
        """Parse a situation before the API accepts it as a calculation."""
        simulation, system = self._create_simulation(household, reform, spm=spm)
        _list_moved_inputs(simulation)
        household = json.loads(json.dumps(household))
        has_axes = "axes" in household
        requested_computations = get_requested_computations(
            household,
            include_provided_values=has_axes,
            variable_names=set(system.variables) if has_axes else None,
        )
        return PreparedCountryCalculation(
            simulation=simulation,
            system=system,
            household=household,
            requested_computations=requested_computations,
            has_axes=has_axes,
            spm_requested=spm_requested,
        )

    def _create_simulation(
        self,
        household: dict,
        reform: dict | None,
        spm: dict | None = None,
    ) -> tuple[Simulation, TaxBenefitSystem]:
        selection = normalize_spm_selection(getattr(self, "country_id", ""), spm)
        normalized_reform = None
        if reform:
            system = self.tax_benefit_system.clone()
            normalized_reform = self._normalize_reform_values(reform, system)
        else:
            system = self.tax_benefit_system
        household = read_number_inputs(household, system)

        if self._simulation_accepts_tax_benefit_system():
            if normalized_reform:
                self._apply_reform_to_system(system, normalized_reform)
            simulation = self.country_package.Simulation(
                tax_benefit_system=system,
                situation=household,
                **({"spm": selection} if selection is not None else {}),
            )
            return simulation, simulation.tax_benefit_system

        simulation_kwargs = {"situation": household}
        if selection is not None:
            simulation_kwargs["spm"] = selection
        if normalized_reform:
            simulation_kwargs["reform"] = normalized_reform
        simulation = self.country_package.Simulation(**simulation_kwargs)
        return simulation, simulation.tax_benefit_system

    def _simulation_accepts_tax_benefit_system(self) -> bool:
        simulation_signature = inspect.signature(self.country_package.Simulation)
        return "tax_benefit_system" in simulation_signature.parameters

    def _normalize_reform_values(
        self,
        reform: dict,
        system: TaxBenefitSystem,
    ) -> dict:
        normalized_reform = {}
        for parameter_name, parameter_updates in reform.items():
            parameter = get_parameter(system.parameters, parameter_name)
            # The conversion find_unreadable_policy_inputs tries before a
            # calculation request is accepted.
            value_type = conversion_type(parameter.values_list[-1].value)
            normalized_reform[parameter_name] = {
                time_period: convert_reform_value(value, value_type)
                for time_period, value in parameter_updates.items()
            }
        return normalized_reform

    def _apply_reform_to_system(
        self,
        system: TaxBenefitSystem,
        reform: dict,
    ) -> None:
        for parameter_name, parameter_updates in reform.items():
            parameter = get_parameter(system.parameters, parameter_name)
            for time_period, value in parameter_updates.items():
                start_instant, end_instant = time_period.split(".")
                parameter.update(
                    start=instant(start_instant),
                    stop=instant(end_instant),
                    value=value,
                )


def create_policy_reform(policy_data: dict) -> dict:
    """Create a policy reform.

    Args:
        policy_data (dict): The policy data.

    Returns:
        dict: The reform.

    """

    def modify_parameters(parameters: ParameterNode) -> ParameterNode:
        for path, values in policy_data.items():
            node = parameters
            for step in path.split("."):
                if "[" in step:
                    child_name, index = step.split("[")
                    index = int(index[:-1])
                    node = node.children[child_name].brackets[index]
                else:
                    node = node.children[step]
            for period, value in values.items():
                start, end = period.split(".")
                node_type = type(node.values_list[-1].value)
                if node_type is int:
                    # '0' is of type int by default, but usually we want to cast to
                    # float.
                    node_type = float
                if node.values_list[-1].value is None:
                    node_type = float
                node.update(
                    start=instant(start),
                    stop=instant(end),
                    value=node_type(value),
                )

        return parameters

    class reform(Reform):  # noqa: N801  # policyengine-core uses the class name as the reform key
        def apply(self) -> None:
            self.modify_parameters(modify_parameters)

    return reform


def get_requested_computations(
    household: dict,
    *,
    include_provided_values: bool = False,
    variable_names: set[str] | None = None,
) -> list[tuple[str, str, str, str]]:
    """List the (entity plural, entity id, variable, period) cells to compute.

    A cell is requested when its value is None, or, with
    ``include_provided_values``, whatever its value. ``variable_names`` keeps only
    cells for those variables.
    """
    return [
        (entity_plural, entity_id, variable_name, period)
        for entity_plural, entities in _dict_items(household)
        for entity_id, variables in _dict_items(entities)
        for variable_name, values in _dict_items(variables)
        if variable_names is None or variable_name in variable_names
        for period, value in _dict_items(values)
        if include_provided_values or value is None
    ]


def _dict_items(value: object) -> Iterable[tuple[str, Any]]:
    """Return a dictionary's items, or nothing for any other value."""
    return value.items() if isinstance(value, dict) else ()


# One loaded model for each country in the one country list.
COUNTRIES = {
    country_id: PolicyEngineCountry(package_name, country_id)
    for country_id, package_name in zip(
        constants.COUNTRIES, constants.COUNTRY_PACKAGE_NAMES, strict=True
    )
}
