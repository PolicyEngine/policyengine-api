"""Calculations for stored and request-supplied households, with result caching."""

from __future__ import annotations

import time
from contextlib import suppress
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import date
from math import isclose, prod
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from policyengine_api.constants import COUNTRY_PACKAGE_VERSIONS, POLICYENGINE_VERSION
from policyengine_api.data.orm import get_v1_session_factory
from policyengine_api.data.v1_models import (
    Household,
    Policy,
)
from policyengine_api.observability import runtime as observability_runtime
from policyengine_api.observability.stages import HOUSEHOLD_STAGES, Stage
from policyengine_api.runtime_cache.core import record_cache_event
from policyengine_api.runtime_cache.dependencies import get_runtime_cache_context
from policyengine_api.runtime_cache.household_calculations import (
    CachedHouseholdCalculation,
    HouseholdCalculationCache,
    HouseholdCalculationIdentity,
)
from policyengine_api.services.policy_service import PolicyNotFoundError
from policyengine_api.spm import (
    normalize_spm_selection,
    resolved_spm_configuration,
    validate_spm_calculation_provenance,
)
from policyengine_api.utils import get_safe_json
from policyengine_api.utils.deprecated_inputs import drop_deprecated_inputs
from policyengine_api.utils.household_policy_validation import (
    find_unreadable_policy_inputs,
)
from policyengine_api.utils.input_validation import find_invalid_inputs

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session, sessionmaker


@dataclass(frozen=True)
class CalculationResult:
    """One country-package calculation: the household, warnings and SPM receipt."""

    household: dict
    warnings: tuple[str, ...] = ()
    spm_provenance: dict | None = None


@dataclass(frozen=True)
class HouseholdCalculationResult:
    """A household calculation as returned to the route, and whether it was cached."""

    household: dict
    warnings: tuple[str, ...] = ()
    cached: bool = False
    spm_provenance: dict | None = None


@dataclass(frozen=True)
class HouseholdCalculationOptions:
    """How to calculate a request-supplied household.

    ``add_missing`` returns every yearly, monthly and eternal variable the household
    leaves out, ``spm`` is the SPM selection to calculate with, and
    ``spm_requested`` says whether the caller sent that selection rather than
    relying on the bundle's default.
    """

    add_missing: bool = False
    spm: dict | None = None
    spm_requested: bool = False


DEFAULT_CALCULATION_OPTIONS = HouseholdCalculationOptions()

# Entity plural, entity ID, variable and period in the finished answer.
InputDefaults = dict[tuple[str, str, str, str], bool | int | float | str]


@dataclass(frozen=True)
class PreparedHouseholdCalculation:
    """Validated request inputs ready for calculation after cache lookup."""

    country: Any
    household_json: dict
    policy_json: dict
    spm: dict | None
    spm_requested: bool
    warnings: tuple[str, ...]
    country_calculation: Any | None = None
    omitted_inputs: InputDefaults = field(default_factory=dict)

    def spm_options(self) -> dict:
        """Return the country model's options for the chosen measurement."""
        if self.spm is None:
            return {}
        return {"spm": self.spm, "spm_requested": self.spm_requested}

    def parse(self) -> PreparedHouseholdCalculation:
        """Build the simulation once for calculation and input lookup."""
        prepare = getattr(self.country, "prepare_calculation", None)
        if self.country_calculation is not None or not callable(prepare):
            return self
        calculation = prepare(
            self.household_json, self.policy_json, **self.spm_options()
        )
        return replace(self, country_calculation=calculation)


class HouseholdNotFoundError(LookupError):
    """Raised when the stored household does not exist in the requested country."""


class InvalidHouseholdInputsError(ValueError):
    """Raised when a household or policy has inputs the country model cannot use.

    These are names the country model does not know, axes policyengine-core
    cannot expand and, for a calculation request, parts of the policy the
    calculation cannot read.
    """

    def __init__(self, invalid_inputs: list[Any]) -> None:
        """Keep the invalid inputs so the route can report them."""
        self.invalid_inputs = invalid_inputs
        super().__init__("Household or policy contains invalid inputs")


def _validated_spm_provenance(
    spm_provenance: object,
    expected_selection: dict | None,
) -> dict | None:
    if expected_selection is None:
        if spm_provenance is None:
            return None
        msg = "Unexpected SPM provenance for a calculation without SPM"
        raise ValueError(msg)
    receipt = validate_spm_calculation_provenance(spm_provenance)
    canonical_config = resolved_spm_configuration(receipt).model_dump(mode="json")
    if canonical_config != expected_selection:
        msg = "SPM calculation configuration differs from the request"
        raise ValueError(msg)
    return receipt.model_dump(mode="json", by_alias=True)


def get_household_year(household: dict) -> int | str:
    """Return the year of the first age entered for ``you``, or the current year.

    This is the period used when filling in missing yearly variables.
    """
    household_year: int | str = date.today().year  # noqa: DTZ011  # the default period is the host's local calendar year
    ages: object = household
    for key in ("people", "you", "age"):
        ages = ages.get(key) if isinstance(ages, dict) else None
    # An age given without periods names no year.
    if isinstance(ages, dict) and ages:
        household_year = next(iter(ages))
    return household_year


def add_yearly_variables(
    household: dict,
    country_id: str,
    countries: dict | None = None,
) -> tuple[dict, InputDefaults]:
    """Request missing results in place and return blank inputs for the answer.

    Formulas and inputs without a metadata default, including text and dates,
    get None for the household's year. Keep existing entries in their own
    periods and leave malformed groups and entities for the input checks.
    """
    if countries is None:
        from policyengine_api.country import (  # noqa: PLC0415  # country imports this module and loads every country model
            COUNTRIES,
        )

        countries = COUNTRIES
    metadata = countries.get(country_id).metadata
    variables = metadata["variables"]
    entities = metadata["entities"]
    household_year = get_household_year(household)
    omitted_inputs: InputDefaults = {}

    for variable in variables.values():
        if variable["definitionPeriod"] not in ("year", "month", "eternity"):
            continue
        plural = entities[variable["entity"]]["plural"]
        entity_group = household.get(plural, {})
        if not isinstance(entity_group, dict):
            continue
        name = variable["name"]
        for entity_id, entity in entity_group.items():
            if not isinstance(entity, dict) or name in entity:
                continue
            if variable["isInputVariable"] and variable["defaultValue"] is not None:
                # The country adapter writes period keys as JSON strings.
                key = (plural, entity_id, name, str(household_year))
                omitted_inputs[key] = variable["defaultValue"]
            else:
                entity[name] = {household_year: None}
    return household, omitted_inputs


def _input_default(
    variable: dict, points: int | None, *, default: bool | float | str
) -> object:
    """Keep the metadata type for a single value and the model type on a chart."""
    if points is None:
        return get_safe_json(default)
    value_type = variable.get("valueType")
    if value_type == "float":
        default = float(default)
    elif value_type == "int":
        default = int(default)
    elif value_type == "bool":
        default = bool(default)
    return [get_safe_json(default)] * points


def _is_default(used: object, default: object) -> bool:
    """Compare a stored value with the default, up to the model's 32-bit rounding."""
    if isinstance(used, list) and isinstance(default, list):
        return all(map(_is_default, used, default))
    if isinstance(used, (int, float)) and isinstance(default, (int, float)):
        return isclose(used, default, rel_tol=1e-6)
    return used == default


def _input_value(
    prepared: PreparedHouseholdCalculation,
    cell: tuple[str, str, str, str],
    default: object,
) -> object:
    """Keep the default and its type unless the model used a different value."""
    with suppress(Exception):
        used = prepared.country.read_input(prepared.country_calculation, cell)
        if isinstance(default, list) and (
            not isinstance(used, list) or len(used) != len(default) or None in used
        ):
            return default
        if used is not None and not _is_default(used, default):
            return used
    return default


def _restore_inputs(prepared: PreparedHouseholdCalculation, household: dict) -> None:
    """Return blank inputs after the last calculation that can observe an entry."""
    if not prepared.omitted_inputs:
        return
    calculation = prepared.country_calculation
    simulation = getattr(calculation, "simulation", None)
    system = getattr(calculation, "system", None)
    # Core records each input that was set, by the household, by axes or by the
    # country model, which moves US pay to another input. A reform can give an
    # input a formula, and its calculated value isn't in the record.
    stored = (
        set(simulation.get_input_variables(include_computed_variables=False))
        if simulation is not None
        else set()
    )
    axes = household.get("axes") or []
    points = prod(group[0]["count"] for group in axes) if "axes" in household else None
    for cell, default in prepared.omitted_inputs.items():
        plural, entity_id, name, period = cell
        variable = prepared.country.metadata["variables"][name]
        value = _input_default(variable, points, default=default)
        model_variable = system.get_variable(name) if system is not None else None
        if name in stored or (
            model_variable is not None and not model_variable.is_input_variable()
        ):
            value = _input_value(prepared, cell, value)
        household[plural][entity_id][name] = {period: value}


class HouseholdCalculationService:
    """Orchestrate stored-household calculations with short DB scopes."""

    def __init__(
        self,
        primary_session_factory: sessionmaker[Session] | None = None,
        cache: HouseholdCalculationCache | None = None,
        country_provider: Callable[[], dict] | None = None,
    ) -> None:
        """Inject the session factory, cache and country source, or use the defaults."""
        self._injected_primary_session_factory = primary_session_factory
        if cache is None:
            context = get_runtime_cache_context()
            cache = HouseholdCalculationCache(context.client, context.namespace)
        self._cache = cache
        self._country_provider = country_provider

    @property
    def _primary_sessions(self) -> sessionmaker[Session]:
        return self._injected_primary_session_factory or get_v1_session_factory()

    def _countries(self) -> dict:
        if self._country_provider is not None:
            return self._country_provider()
        from policyengine_api.country import (  # noqa: PLC0415  # country imports this module and loads every country model
            COUNTRIES,
        )

        return COUNTRIES

    @staticmethod
    def _cache_identity(
        country_id: str,
        household: Household,
        policy: Policy,
        api_version: str,
        spm: dict | None = None,
    ) -> HouseholdCalculationIdentity:
        return HouseholdCalculationIdentity(
            country_id=country_id,
            household_id=household.id,
            policy_id=policy.id,
            household_hash=household.household_hash,
            policy_hash=policy.policy_hash,
            country_package_version=api_version,
            policyengine_version=POLICYENGINE_VERSION,
            spm=spm,
        )

    def _get_inputs(
        self,
        country_id: str,
        household_id: int,
        policy_id: int,
    ) -> tuple[Household | None, Policy | None]:
        with self._primary_sessions() as session:
            household = session.scalar(
                select(Household).where(
                    Household.country_id == country_id,
                    Household.id == household_id,
                )
            )
            policy = session.scalar(
                select(Policy).where(
                    Policy.country_id == country_id,
                    Policy.id == policy_id,
                )
            )
            return household, policy

    @observability_runtime.span(HOUSEHOLD_STAGES.name(Stage.HOUSEHOLD_CACHE_WRITE))
    def _store_result(
        self,
        identity: HouseholdCalculationIdentity,
        calculation: HouseholdCalculationResult,
    ) -> None:
        self._cache.set(
            identity,
            CachedHouseholdCalculation(
                household=calculation.household,
                warnings=calculation.warnings,
                spm_provenance=calculation.spm_provenance,
            ),
        )

    def calculate_stored_household(
        self,
        country_id: str,
        household_id: int,
        policy_id: int,
        *,
        on_accepted: Callable[[], object] | None = None,
    ) -> HouseholdCalculationResult:
        """Calculate a saved household under a saved policy, reusing a cached result.

        Raise HouseholdNotFoundError or PolicyNotFoundError if either is missing in this
        country, and InvalidHouseholdInputsError for unrecognised inputs.
        ``on_accepted`` runs once the inputs have loaded, before the cache lookup and
        calculation.
        """
        api_version = COUNTRY_PACKAGE_VERSIONS[country_id]
        with observability_runtime.span(
            HOUSEHOLD_STAGES.name(Stage.HOUSEHOLD_LOAD_INPUTS)
        ):
            household, policy = self._get_inputs(
                country_id,
                household_id,
                policy_id,
            )
            if household is None:
                raise HouseholdNotFoundError(household_id)
            if policy is None:
                raise PolicyNotFoundError(policy_id)
            household_inputs = deepcopy(household.household_json)
            # A household saved without a selection never chose a measurement,
            # so its replay keeps the historical output set rather than failing
            # closed.
            saved_spm = household_inputs.pop("spm", None)
            spm = normalize_spm_selection(country_id, saved_spm, stored=True)
            if on_accepted is not None:
                # Bind before this stage ends so its span carries the same
                # identifier as the cache and calculation stages that follow.
                on_accepted()
        cache_identity = self._cache_identity(
            country_id,
            household,
            policy,
            api_version,
            spm,
        )
        with observability_runtime.span(
            HOUSEHOLD_STAGES.name(Stage.HOUSEHOLD_CACHE_LOOKUP)
        ):
            cached = self._cache.get(cache_identity)
        if cached is not None:
            return HouseholdCalculationResult(
                household=cached.household,
                warnings=cached.warnings,
                cached=True,
                spm_provenance=cached.spm_provenance,
            )

        with observability_runtime.span(
            HOUSEHOLD_STAGES.name(Stage.HOUSEHOLD_INPUT_NORMALIZATION)
        ):
            prepared = self._prepare_inputs(
                country_id,
                household_inputs,
                policy.policy_json,
                HouseholdCalculationOptions(
                    add_missing=True, spm=spm, spm_requested=saved_spm is not None
                ),
                stored=True,
            )

        calculation_started_at = time.perf_counter()
        try:
            calculation = self.calculate_prepared_household(prepared)
        except Exception:
            record_cache_event(
                family="household-calculation",
                event="recompute-failed",
                started_at=calculation_started_at,
                severity="WARNING",
            )
            raise
        record_cache_event(
            family="household-calculation",
            event="recompute",
            started_at=calculation_started_at,
        )
        self._store_result(cache_identity, calculation)
        return calculation

    def prepare_household_calculation(
        self,
        country_id: str,
        household_json: dict,
        policy_json: dict,
        *,
        options: HouseholdCalculationOptions = DEFAULT_CALCULATION_OPTIONS,
    ) -> PreparedHouseholdCalculation:
        """Validate request inputs before accepting a calculation."""
        spm = normalize_spm_selection(country_id, options.spm)
        return self._prepare_inputs(
            country_id,
            deepcopy(household_json),
            policy_json,
            replace(options, spm=spm),
            stored=False,
        )

    def _prepare_inputs(
        self,
        country_id: str,
        household_json: dict,
        policy_json: dict,
        options: HouseholdCalculationOptions,
        *,
        stored: bool,
    ) -> PreparedHouseholdCalculation:
        """Prepare a copy of a saved or request-supplied household for the model."""
        countries = self._countries()
        country = countries.get(country_id)
        omitted_inputs: InputDefaults = {}
        if options.add_missing:
            household_json, omitted_inputs = add_yearly_variables(
                household_json,
                country_id,
                countries,
            )

        deprecated_inputs = drop_deprecated_inputs(household_json)
        household_json = deprecated_inputs.household
        # Check axes after dropping deprecated ones. Only a policy supplied
        # with the request needs its shape, period keys and values checked.
        invalid_inputs = find_invalid_inputs(
            household_json, policy_json, country.metadata
        )
        if not stored:
            invalid_inputs.extend(
                find_unreadable_policy_inputs(policy_json, country.metadata, country_id)
            )
        if invalid_inputs:
            raise InvalidHouseholdInputsError(invalid_inputs)

        return PreparedHouseholdCalculation(
            country=country,
            household_json=household_json,
            policy_json=policy_json,
            spm=options.spm,
            spm_requested=options.spm_requested,
            warnings=tuple(warning.message for warning in deprecated_inputs.warnings),
            omitted_inputs=omitted_inputs,
        )

    def calculate_prepared_household(
        self,
        prepared: PreparedHouseholdCalculation,
    ) -> HouseholdCalculationResult:
        """Calculate inputs already accepted by ``prepare_household_calculation``."""
        with observability_runtime.span(
            HOUSEHOLD_STAGES.name(Stage.HOUSEHOLD_CALCULATION)
        ):
            if prepared.omitted_inputs:
                prepared = prepared.parse()
            calculation_options = prepared.spm_options()
            if prepared.country_calculation is not None:
                calculation_options["prepared"] = prepared.country_calculation
            raw_calculation = prepared.country.calculate(
                prepared.household_json,
                prepared.policy_json,
                **calculation_options,
            )
        if isinstance(raw_calculation, dict):
            household = raw_calculation
            calculation_warnings = ()
        else:
            household = raw_calculation.household
            calculation_warnings = tuple(getattr(raw_calculation, "warnings", ()))
        spm_provenance = _validated_spm_provenance(
            getattr(raw_calculation, "spm_provenance", None),
            prepared.spm,
        )
        _restore_inputs(prepared, household)
        return HouseholdCalculationResult(
            household=household,
            warnings=(prepared.warnings + calculation_warnings),
            spm_provenance=spm_provenance,
        )

    @observability_runtime.span(
        HOUSEHOLD_STAGES.name(Stage.HOUSEHOLD_INPUT_NORMALIZATION)
    )
    def parse_prepared_household(
        self,
        prepared: PreparedHouseholdCalculation,
        *,
        on_accepted: Callable[[], object] | None = None,
    ) -> PreparedHouseholdCalculation:
        """Parse a prepared situation without performing requested calculations."""
        prepared = prepared.parse()
        if on_accepted is not None:
            # Situation parsing succeeded. Bind before this stage span ends so
            # it participates in the accepted calculation's identifier query.
            on_accepted()
        return prepared

    def calculate_household(
        self,
        country_id: str,
        household_json: dict,
        policy_json: dict,
        *,
        options: HouseholdCalculationOptions = DEFAULT_CALCULATION_OPTIONS,
    ) -> HouseholdCalculationResult:
        """Validate and calculate request-provided household and policy data."""
        prepared = self.prepare_household_calculation(
            country_id,
            household_json,
            policy_json,
            options=options,
        )
        return self.calculate_prepared_household(prepared)
