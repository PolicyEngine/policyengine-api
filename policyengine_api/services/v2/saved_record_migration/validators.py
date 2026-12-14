"""Checks the one-time migration makes on rows it has already read (D4 · 1).

An API v1 report is rebuilt from its report output and simulations as API
v1's report spec reads them (``policyengine_api.services.report_spec_service``),
and an API v1 region is translated through the catalog's region reference
files, which pair each catalog region with the API v1 region it replaces
(``v1_code``). A row that can't be migrated raises
``SavedRecordMigrationRefusal`` with a reason, and keeps its API v1
reference.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import ValidationError

from policyengine_api.services.v2.saved_record_migration.types import (
    FailureReason,
    V1ReportDefinition,
    V1ReportKind,
)
from policyengine_api.services.v2.user_dynamics.types import (
    UserDynamicCreationInput,
)

if TYPE_CHECKING:
    from collections.abc import Iterable
    from uuid import UUID

    from policyengine_api.data.v2.catalog.region_references import RegionReference
    from policyengine_api.services.v2.saved_record_migration.types import (
        PendingSavedRecord,
        V1ReportRecord,
        V1SimulationRecord,
    )

_POPULATION_KINDS = {
    "geography": V1ReportKind.ECONOMY,
    "household": V1ReportKind.HOUSEHOLD,
}
_NATIONAL_REGIONS = {"uk": "uk", "us": "us"}
_US_STATE_CODE_LENGTH = 2


class SavedRecordMigrationRefusal(Exception):  # noqa: N818  # a refusal, not a programming error
    """A saved record can't be migrated, for ``reason``; it keeps its API v1 ID."""

    def __init__(self, reason: FailureReason, message: str) -> None:
        """Keep ``reason`` for the row's result and ``message`` as its detail."""
        super().__init__(message)
        self.reason = reason


class ReportSubmissionRefusedError(Exception):
    """The simulation service refused a report definition (a 400 or 422 about it).

    ``code`` is the service's error code, such as ``unknown_region``.
    """

    def __init__(self, code: str, message: str) -> None:
        """Keep the service's ``code`` with its ``message``."""
        super().__init__(message)
        self.code = code


class ReportSubmissionUnavailableError(Exception):
    """The simulation service could not answer; the report may be retried."""


def _unreadable(message: str) -> SavedRecordMigrationRefusal:
    return SavedRecordMigrationRefusal(FailureReason.V1_REPORT_UNREADABLE, message)


def _report_year(report: V1ReportRecord) -> int:
    year = (report.year or "").strip()
    if not year.isdigit():
        msg = f"API v1 report {report.report_id}'s year isn't a number: {report.year!r}"
        raise _unreadable(msg)
    return int(year)


def _legacy_household_id(simulation: V1SimulationRecord) -> int:
    population = simulation.population_id.strip()
    if not population.isdigit():
        msg = (
            f"API v1 simulation {simulation.simulation_id} names household "
            f"{simulation.population_id!r}, not a household ID"
        )
        raise _unreadable(msg)
    return int(population)


def _check_simulations(
    report: V1ReportRecord,
    baseline: V1SimulationRecord,
    reform: V1SimulationRecord | None,
) -> V1ReportKind:
    if baseline.simulation_id != report.simulation_1_id or (
        (reform.simulation_id if reform is not None else None) != report.simulation_2_id
    ):
        msg = (
            f"API v1 report {report.report_id}'s simulations are not the ones it names"
        )
        raise _unreadable(msg)
    simulations = [baseline] if reform is None else [baseline, reform]
    if any(simulation.country_id != report.country_id for simulation in simulations):
        msg = f"API v1 report {report.report_id} names a simulation of another country"
        raise _unreadable(msg)
    kinds = {simulation.population_type for simulation in simulations}
    if len(kinds) != 1 or not kinds <= set(_POPULATION_KINDS):
        msg = (
            f"API v1 report {report.report_id}'s simulations have population types "
            f"{sorted(kinds)}, not one of geography or household"
        )
        raise _unreadable(msg)
    return _POPULATION_KINDS[kinds.pop()]


def validate_v1_report(
    report: V1ReportRecord,
    baseline: V1SimulationRecord,
    reform: V1SimulationRecord | None,
) -> V1ReportDefinition:
    """Return the API v1 report's definition, as API v1's report spec reads it.

    ``baseline`` is the report's simulation 1 and ``reform`` its simulation
    2, None for a report of one simulation. Raise SavedRecordMigrationRefusal
    (``v1_report_unreadable``) when the simulations aren't the report's, are
    of another country or of different population types, cover different
    regions or households, or when the year isn't a number.
    """
    kind = _check_simulations(report, baseline, reform)
    year = _report_year(report)
    if kind is V1ReportKind.HOUSEHOLD:
        household_id = _legacy_household_id(baseline)
        if reform is not None and _legacy_household_id(reform) != household_id:
            msg = f"API v1 report {report.report_id} compares two different households"
            raise _unreadable(msg)
        return V1ReportDefinition(
            country_id=report.country_id,
            legacy_report_id=report.report_id,
            kind=kind,
            year=year,
            region=None,
            legacy_household_id=household_id,
            baseline_policy_id=baseline.policy_id,
            reform_policy_id=None if reform is None else reform.policy_id,
        )
    if reform is not None and reform.population_id != baseline.population_id:
        msg = f"API v1 report {report.report_id} compares two different regions"
        raise _unreadable(msg)
    return V1ReportDefinition(
        country_id=report.country_id,
        legacy_report_id=report.report_id,
        kind=kind,
        year=year,
        region=baseline.population_id,
        legacy_household_id=None,
        baseline_policy_id=baseline.policy_id,
        # API v1 runs a report of one economy simulation with its policy on both
        # sides (ReportSpecService.build_report_spec).
        reform_policy_id=(baseline if reform is None else reform).policy_id,
    )


def saved_dynamic_input(
    record: PendingSavedRecord, dynamic_id: UUID
) -> UserDynamicCreationInput:
    """Return the saved dynamic a saved reform's model assumptions get.

    It has the saved reform's owner, country, name and description. Raise
    SavedRecordMigrationRefusal (``saved_dynamic_not_valid``) when a saved
    dynamic can't take them, such as a description over 10,000 characters,
    which a saved reform's unbounded description may be.
    """
    try:
        return UserDynamicCreationInput.model_validate(
            {
                "country_id": record.country_id,
                "user_id": record.user_id,
                "dynamic_id": dynamic_id,
                "name": record.name,
                "description": record.description,
            }
        )
    except ValidationError as error:
        fields = ", ".join(str(detail["loc"][0]) for detail in error.errors())
        msg = f"a saved dynamic can't take the saved reform's {fields}"
        raise SavedRecordMigrationRefusal(
            FailureReason.SAVED_DYNAMIC_NOT_VALID, msg
        ) from error


def _spelled_as_v1_matches(country_id: str, v1_region: str) -> str:
    """Spell an API v1 region as API v1 normalised it before running it.

    A blank region is the country. In the UK, a region without a type is a
    nation, lower-cased with spaces as underscores (``normalise_uk_region``);
    in the US, a bare two-letter state code is that state
    (``normalize_us_region``).
    """
    region = v1_region.strip()
    if region == "":
        return _NATIONAL_REGIONS[country_id]
    if "/" in region:
        region_type, _, value = region.partition("/")
        if country_id == "uk" and region_type.lower() == "country":
            return f"country/{value.strip().lower().replace(' ', '_')}"
        return region
    if country_id == "uk" and region.lower() != "uk":
        return f"country/{region.lower().replace(' ', '_')}"
    if (
        country_id == "us"
        and region.lower() != "us"
        and len(region) == _US_STATE_CODE_LENGTH
    ):
        return f"state/{region.lower()}"
    return region


def require_catalog_region_code(
    country_id: str, v1_region: str, references: Iterable[RegionReference]
) -> str:
    """Return the catalog code of the region an API v1 economy report ran on.

    The API v1 region matches a region's ``v1_code``, or its catalog code, ignoring
    case: a UK constituency or local authority by name (its API v1 code) or by
    ONS code (its catalog code). Raise SavedRecordMigrationRefusal
    (``unknown_region``) when no region of the country matches.
    """
    spelled = _spelled_as_v1_matches(country_id, v1_region).casefold()
    by_spelling: dict[str, str] = {}
    for reference in references:
        by_spelling.setdefault(reference.code.casefold(), reference.code)
        if reference.v1_code is not None:
            by_spelling.setdefault(reference.v1_code.casefold(), reference.code)
    if spelled not in by_spelling:
        msg = f"{country_id} has no catalog region for API v1 region {v1_region!r}"
        raise SavedRecordMigrationRefusal(FailureReason.UNKNOWN_REGION, msg)
    return by_spelling[spelled]
