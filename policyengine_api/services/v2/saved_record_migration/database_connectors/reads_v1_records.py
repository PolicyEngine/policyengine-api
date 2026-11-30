"""Reads of the API v1 records saved records name, through the API v1 mapped models.

The migration only reads API v1's database. Each read returns detached values,
so nothing it returns needs its session afterwards.
"""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING

from sqlalchemy import select

from policyengine_api.data.v1_models import (
    Household,
    Policy,
    ReportOutput,
    ReportOutputRun,
    Simulation,
)
from policyengine_api.services.v2.households.types import LegacyHouseholdSnapshot
from policyengine_api.services.v2.policies.types import LegacyPolicySnapshot
from policyengine_api.services.v2.saved_record_migration.types import (
    V1ReportRecord,
    V1ReportResult,
    V1SimulationRecord,
)

if TYPE_CHECKING:
    from collections.abc import Collection

    from sqlalchemy.orm import Session


def read_v1_policy_snapshot(
    session: Session, *, country_id: str, policy_id: int
) -> LegacyPolicySnapshot | None:
    """Return a detached copy of the API v1 policy, or None when it doesn't exist.

    Raise pydantic's ValidationError when the stored row can't be a
    snapshot, such as a policy JSON that isn't an object.
    """
    policy = session.scalars(
        select(Policy).where(Policy.id == policy_id, Policy.country_id == country_id)
    ).first()
    if policy is None:
        return None
    return LegacyPolicySnapshot.model_validate(
        {
            "country_id": policy.country_id,
            "legacy_policy_id": policy.id,
            "label": policy.label,
            "api_version": policy.api_version,
            "policy_json": copy.deepcopy(policy.policy_json),
            "source_policy_hash": policy.policy_hash,
        }
    )


def read_v1_household_snapshot(
    session: Session, *, country_id: str, household_id: int
) -> LegacyHouseholdSnapshot | None:
    """Return a detached copy of the API v1 household, or None when it doesn't exist.

    Raise pydantic's ValidationError when the stored row can't be a snapshot.
    """
    household = session.scalars(
        select(Household).where(
            Household.id == household_id, Household.country_id == country_id
        )
    ).first()
    if household is None:
        return None
    return LegacyHouseholdSnapshot.model_validate(
        {
            "country_id": household.country_id,
            "legacy_household_id": household.id,
            "label": household.label,
            "api_version": household.api_version,
            "household_json": copy.deepcopy(household.household_json),
            "source_household_hash": household.household_hash,
        }
    )


def read_v1_report(
    session: Session, *, country_id: str, report_id: int
) -> V1ReportRecord | None:
    """Return the API v1 report output's defining fields, or None without one."""
    row = session.execute(
        select(
            ReportOutput.country_id,
            ReportOutput.id,
            ReportOutput.year,
            ReportOutput.simulation_1_id,
            ReportOutput.simulation_2_id,
        ).where(ReportOutput.id == report_id, ReportOutput.country_id == country_id)
    ).first()
    if row is None:
        return None
    return V1ReportRecord(
        country_id=row.country_id,
        report_id=row.id,
        year=row.year,
        simulation_1_id=row.simulation_1_id,
        simulation_2_id=row.simulation_2_id,
    )


def read_v1_simulations(
    session: Session, *, country_id: str, simulation_ids: Collection[int]
) -> dict[int, V1SimulationRecord]:
    """Return the country's API v1 simulations among ``simulation_ids``, by ID."""
    rows = session.execute(
        select(
            Simulation.id,
            Simulation.country_id,
            Simulation.population_type,
            Simulation.population_id,
            Simulation.policy_id,
        ).where(
            Simulation.id.in_(sorted(simulation_ids)),
            Simulation.country_id == country_id,
        )
    ).all()
    return {
        row.id: V1SimulationRecord(
            simulation_id=row.id,
            country_id=row.country_id,
            population_type=row.population_type,
            population_id=row.population_id,
            policy_id=row.policy_id,
        )
        for row in rows
    }


def read_v1_report_result(
    session: Session, *, country_id: str, report_id: int
) -> V1ReportResult | None:
    """Return the API v1 report output's stored result, or None when it doesn't exist.

    The package version is its latest successful run's, when API v1 recorded one.
    """
    row = session.execute(
        select(ReportOutput.output, ReportOutput.latest_successful_run_id).where(
            ReportOutput.id == report_id, ReportOutput.country_id == country_id
        )
    ).first()
    if row is None:
        return None
    country_package_version = (
        None
        if row.latest_successful_run_id is None
        else session.scalar(
            select(ReportOutputRun.country_package_version).where(
                ReportOutputRun.id == row.latest_successful_run_id
            )
        )
    )
    return V1ReportResult(
        output=copy.deepcopy(row.output),
        country_package_version=country_package_version,
    )
