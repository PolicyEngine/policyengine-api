"""Canonical SQLModel tables for v2 simulations and their runs."""

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any
from uuid import UUID

import sqlalchemy as sa
from sqlmodel import Field, Relationship, SQLModel

from policyengine_api.data.v2.models.base import (
    UNFAILED_UNFORCED_RUNS,
    TimestampedModel,
    enum_type,
    sha256_digest_check,
    utc_now,
)
from policyengine_api.data.v2.models.households import Household
from policyengine_api.data.v2.models.metadata import (
    Dataset,
    Region,
    TaxBenefitModelVersion,
)
from policyengine_api.data.v2.models.policies import Dynamic, Policy

if TYPE_CHECKING:
    from policyengine_api.data.v2.models.reports import Report
    from policyengine_api.data.v2.models.run_results import (
        CliffImpact,
        Inequality,
        Poverty,
    )


class SimulationStatus(StrEnum):
    """Lifecycle state of one run of a v2 simulation."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class SimulationType(StrEnum):
    """Whether a simulation runs on one household or on a population dataset."""

    HOUSEHOLD = "household"
    ECONOMY = "economy"


class Simulation(TimestampedModel, table=True):
    """A simulation of exactly one household or one dataset, matching its type.

    It defines what to calculate; each calculation of it is a ``SimulationRun``.
    The simulation service writes it, and the Public API the rows it names;
    each service writes only its own tables, and the foreign keys between them
    stay. Deleting its policy, dynamic or region clears that reference; its
    household, input dataset and catalog version cannot be deleted while it
    exists.

    The simulation service finds a simulation by ``definition_key``, the
    SHA-256 of everything that changes its numbers (its country, type,
    policy, dynamic, dataset name, region code, year, filter and SPM
    selection, or its household), in the format ``key_version`` names;
    identical requests share the row. Simulations created before the keys
    have none and are never found by key.

    The unique ``(id, simulation_type)`` is what a household-only table's key
    refers to, so that table accepts only household simulations' runs.
    """

    __tablename__ = "simulations"
    __table_args__ = (
        sa.CheckConstraint(
            "(simulation_type = 'household' AND household_id IS NOT NULL "
            "AND dataset_id IS NULL) OR "
            "(simulation_type = 'economy' AND dataset_id IS NOT NULL "
            "AND household_id IS NULL)",
            name="ck_simulations_type_input",
        ),
        sa.CheckConstraint(
            "(filter_field IS NULL) = (filter_value IS NULL)",
            name="ck_simulations_filter_pair",
        ),
        sa.CheckConstraint(
            "year IS NULL OR year BETWEEN 1900 AND 2200",
            name="ck_simulations_year",
        ),
        sa.UniqueConstraint("key_version", "definition_key"),
        sa.CheckConstraint("key_version > 0", name="ck_simulations_key_version"),
        sha256_digest_check("definition_key", "ck_simulations_definition_key"),
        sa.CheckConstraint(
            "(key_version IS NULL) = (definition_key IS NULL)",
            name="ck_simulations_keys_complete",
        ),
        sa.UniqueConstraint("id", "simulation_type", name="uq_simulations_id_type"),
    )

    simulation_type: SimulationType = Field(
        default=SimulationType.ECONOMY,
        sa_type=enum_type(SimulationType, "v2_simulation_type"),
    )
    dataset_id: UUID | None = Field(
        default=None,
        foreign_key="datasets.id",
        ondelete="RESTRICT",
    )
    household_id: UUID | None = Field(
        default=None,
        foreign_key="households.id",
        ondelete="RESTRICT",
    )
    policy_id: UUID | None = Field(
        default=None,
        foreign_key="policies.id",
        ondelete="SET NULL",
    )
    dynamic_id: UUID | None = Field(
        default=None,
        foreign_key="dynamics.id",
        ondelete="SET NULL",
    )
    tax_benefit_model_version_id: UUID = Field(
        foreign_key="tax_benefit_model_versions.id",
        ondelete="RESTRICT",
        index=True,
    )
    region_id: UUID | None = Field(
        default=None,
        foreign_key="regions.id",
        ondelete="SET NULL",
    )
    filter_field: str | None = Field(default=None, max_length=128)
    filter_value: str | None = Field(default=None, max_length=255)
    filter_strategy: str | None = Field(default=None, max_length=64)
    year: int | None = None
    key_version: int | None = None
    definition_key: str | None = Field(default=None, max_length=64)

    dataset: Dataset | None = Relationship(
        back_populates="input_simulations",
        sa_relationship_kwargs={"foreign_keys": "Simulation.dataset_id"},
    )
    household: Household | None = Relationship(back_populates="simulations")
    policy: Policy | None = Relationship(back_populates="simulations")
    dynamic: Dynamic | None = Relationship(back_populates="simulations")
    tax_benefit_model_version: TaxBenefitModelVersion = Relationship(
        back_populates="simulations"
    )
    region: Region | None = Relationship(back_populates="simulations")
    baseline_reports: list["Report"] = Relationship(
        back_populates="baseline_simulation",
        sa_relationship_kwargs={"foreign_keys": "Report.baseline_simulation_id"},
    )
    reform_reports: list["Report"] = Relationship(
        back_populates="reform_simulation",
        sa_relationship_kwargs={"foreign_keys": "Report.reform_simulation_id"},
    )
    runs: list["SimulationRun"] = Relationship(
        back_populates="simulation",
        cascade_delete=True,
    )


class SimulationRun(TimestampedModel, table=True):
    """One run of a simulation for one year on one catalog and .py version.

    Each run calculates one ``year``. Each year of a budget window is a
    report run naming the two simulation runs it compares: the simulation
    service gives each year simulations of that year, or reuses succeeded
    runs, and the report's own two simulations are its first year's.

    ``tax_benefit_model_version_id``, ``dataset_id`` and ``region_id`` name the
    catalog version, dataset and region the run used, which a run on a newer
    version resolves again. They are foreign keys to the Public API's catalog
    with the same delete rules as the simulation's: the catalog version and
    dataset can't be deleted while a run names them, and deleting the region
    clears the reference. A household simulation's run stores its household in
    ``household_result``; an economy run's output file is ``output_uri``, with
    its SHA-256. Each poverty and inequality result belongs to one run, and so
    does each calculation of its cliff impact (``CliffImpact``), which a
    request asking for cliffs starts apart from the run.

    A simulation has at most one run that hasn't failed for each year, catalog
    version and pair of package versions, which identical requests join; a
    failed run never counts. ``forced`` marks a run a forced re-run created:
    an extra run, outside that rule, that nothing joins.

    The unique ``(id, simulation_id)`` is what a household-only table's key
    refers to, together with its simulation's ``(id, simulation_type)``: a
    household run's recorded variables (``HouseholdRunVariables``) and its
    extra calculations (``HouseholdRunCalculation``).
    """

    __tablename__ = "simulation_runs"
    __table_args__ = (
        sa.CheckConstraint(
            "status NOT IN ('succeeded', 'failed') OR completed_at IS NOT NULL",
            name="ck_simulation_runs_terminal_completion",
        ),
        sa.CheckConstraint(
            "(output_uri IS NULL) = (output_sha256 IS NULL)",
            name="ck_simulation_runs_output_pair",
        ),
        sa.CheckConstraint(
            "output_sha256 IS NULL OR length(output_sha256) = 64",
            name="ck_simulation_runs_output_sha256_length",
        ),
        sa.CheckConstraint(
            "year BETWEEN 1900 AND 2200",
            name="ck_simulation_runs_year",
        ),
        sa.Index(
            "ix_simulation_runs_current_output",
            "simulation_id",
            "year",
            "status",
            "country_package_version",
            "policyengine_version",
            "completed_at",
            "id",
        ),
        sa.Index("ix_simulation_runs_status_started_at", "status", "started_at"),
        sa.UniqueConstraint(
            "id", "simulation_id", name="uq_simulation_runs_id_simulation"
        ),
        sa.Index(
            "uq_simulation_runs_unfailed_unforced_versions",
            "simulation_id",
            "year",
            "tax_benefit_model_version_id",
            "country_package_version",
            "policyengine_version",
            unique=True,
            postgresql_where=sa.text(UNFAILED_UNFORCED_RUNS),
            sqlite_where=sa.text(UNFAILED_UNFORCED_RUNS),
        ),
    )

    simulation_id: UUID = Field(
        foreign_key="simulations.id",
        ondelete="CASCADE",
    )
    year: int
    tax_benefit_model_version_id: UUID = Field(
        foreign_key="tax_benefit_model_versions.id",
        ondelete="RESTRICT",
        index=True,
    )
    country_package_version: str = Field(max_length=128)
    policyengine_version: str = Field(max_length=128)
    dataset_id: UUID | None = Field(
        default=None,
        foreign_key="datasets.id",
        ondelete="RESTRICT",
    )
    region_id: UUID | None = Field(
        default=None,
        foreign_key="regions.id",
        ondelete="SET NULL",
    )
    status: SimulationStatus = Field(
        default=SimulationStatus.PENDING,
        sa_type=enum_type(SimulationStatus, "v2_simulation_status"),
    )
    modal_call_id: str | None = Field(default=None, max_length=255)
    error_message: str | None = None
    started_at: datetime | None = Field(
        default=None,
        sa_type=sa.DateTime(timezone=True),
    )
    completed_at: datetime | None = Field(
        default=None,
        sa_type=sa.DateTime(timezone=True),
    )
    household_result: dict[str, Any] | None = Field(default=None, sa_type=sa.JSON)
    output_uri: str | None = Field(default=None, max_length=2048)
    output_sha256: str | None = Field(default=None, max_length=64)
    forced: bool = Field(default=False, sa_column_kwargs={"server_default": sa.false()})

    simulation: Simulation = Relationship(back_populates="runs")
    poverty_results: list["Poverty"] = Relationship(
        back_populates="simulation_run",
        cascade_delete=True,
    )
    inequalities: list["Inequality"] = Relationship(
        back_populates="simulation_run",
        cascade_delete=True,
    )
    cliff_impacts: list["CliffImpact"] = Relationship(
        back_populates="simulation_run",
        cascade_delete=True,
    )


# The calculations a new request may join: a failed one never counts.
UNFAILED_HOUSEHOLD_CALCULATIONS = "status <> 'failed'"


def _household_only_keys(
    table_name: str,
) -> tuple[sa.ForeignKeyConstraint | sa.CheckConstraint, ...]:
    """Keys and a check that hold a household-only table's row to a household run.

    The row names its run together with the run's simulation, and that
    simulation together with its type, which must be ``household``. Deleting
    the run or the simulation deletes the row. Named here: the naming
    convention's names are longer than PostgreSQL's 63-character limit.
    """
    return (
        sa.ForeignKeyConstraint(
            ["simulation_run_id", "simulation_id"],
            ["simulation_runs.id", "simulation_runs.simulation_id"],
            name=f"fk_{table_name}_run",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["simulation_id", "simulation_type"],
            ["simulations.id", "simulations.simulation_type"],
            name=f"fk_{table_name}_simulation",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "simulation_type = 'household'", name=f"ck_{table_name}_household"
        ),
    )


def _variable_list_check(table_name: str) -> sa.CheckConstraint:
    """Require ``variables`` to be a JSON array of at least one name.

    json_typeof and json_array_length are PostgreSQL's; SQLite, which only the
    unit tests' copy of the schema uses, creates no such check. The CASE keeps
    json_array_length from reading anything but an array.
    """
    return sa.CheckConstraint(
        "CASE WHEN json_typeof(variables) = 'array' "
        "THEN json_array_length(variables) > 0 ELSE false END",
        name=f"ck_{table_name}_variables",
    ).ddl_if(dialect="postgresql")


class HouseholdRunVariables(SQLModel, table=True):
    """The variables a household simulation run calculated, one row per run.

    A writer records the names a household report's request lists, sorted and
    without repeats, when it creates the run; the database checks only that
    they form a non-empty JSON array. A household run with no row calculated
    every variable, as every run did before requests could list them. The
    row is only for a household
    simulation's run (``_household_only_keys``) and is deleted with it.
    """

    __tablename__ = "household_run_variables"
    __table_args__ = (
        *_household_only_keys("household_run_variables"),
        _variable_list_check("household_run_variables"),
    )

    simulation_run_id: UUID = Field(primary_key=True)
    simulation_id: UUID
    simulation_type: SimulationType = Field(
        default=SimulationType.HOUSEHOLD,
        sa_type=enum_type(SimulationType, "v2_simulation_type"),
    )
    variables: list[str] = Field(sa_type=sa.JSON)
    # Kept as the base models declare it, without the base's ``id``: the run's
    # ID is this row's.
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_type=sa.DateTime(timezone=True),
        sa_column_kwargs={"server_default": sa.func.now()},
    )


class HouseholdRunCalculation(TimestampedModel, table=True):
    """One extra calculation of a household simulation run, and its result.

    A household report's run calculates the variables its default view needs;
    its other views ask for more, such as ``marginal_tax_rate`` or an earnings
    variation, as extra calculations of each side's run. ``variables`` are
    the sorted, distinct names to calculate, and ``axes`` the variation, or
    null for the household as entered. ``calculation_key`` is the SHA-256 of
    the two, in the format ``key_version`` names. The household, policy,
    dynamic, year, catalog version and package versions are the run's, so a
    writer should start a calculation only for a run on the current versions;
    the database doesn't check that.

    As for a cliff calculation (``CliffImpact``), the simulation service may
    insert a pending calculation and record its Modal call, or fail it when
    Modal refuses the call; the Modal worker may claim it under its call,
    then write the calculated household (``result``) with ``succeeded``, or
    ``failed`` with its ``code: message`` error. The partial unique index
    allows a run at most one calculation of each request that hasn't failed,
    so a writer can have identical requests join it; a failed one doesn't
    count, so a later request can start another. The
    row is only for a household simulation's run (``_household_only_keys``)
    and is deleted with it. This model writes an absent ``axes`` or
    ``result`` as SQL NULL, not JSON ``null``.
    """

    __tablename__ = "household_run_calculations"
    __table_args__ = (
        *_household_only_keys("household_run_calculations"),
        _variable_list_check("household_run_calculations"),
        sa.CheckConstraint(
            "axes IS NULL OR json_typeof(axes) = 'array'",
            name="ck_household_run_calculations_axes",
        ).ddl_if(dialect="postgresql"),
        sa.CheckConstraint(
            "key_version > 0", name="ck_household_run_calculations_key_version"
        ),
        sha256_digest_check(
            "calculation_key", "ck_household_run_calculations_calculation_key"
        ),
        sa.CheckConstraint(
            "status NOT IN ('succeeded', 'failed') OR completed_at IS NOT NULL",
            name="ck_household_run_calculations_finished_completion",
        ),
        sa.CheckConstraint(
            "(status = 'succeeded') = (result IS NOT NULL)",
            name="ck_household_run_calculations_result_when_succeeded",
        ),
        sa.Index(
            "ix_household_run_calculations_status_started_at", "status", "started_at"
        ),
        sa.Index(
            "uq_household_run_calculations_unfailed",
            "simulation_run_id",
            "key_version",
            "calculation_key",
            unique=True,
            postgresql_where=sa.text(UNFAILED_HOUSEHOLD_CALCULATIONS),
            sqlite_where=sa.text(UNFAILED_HOUSEHOLD_CALCULATIONS),
        ),
    )

    simulation_run_id: UUID = Field(index=True)
    simulation_id: UUID
    simulation_type: SimulationType = Field(
        default=SimulationType.HOUSEHOLD,
        sa_type=enum_type(SimulationType, "v2_simulation_type"),
    )
    variables: list[str] = Field(sa_type=sa.JSON)
    axes: list[Any] | None = Field(default=None, sa_type=sa.JSON(none_as_null=True))
    key_version: int
    calculation_key: str = Field(max_length=64)
    status: SimulationStatus = Field(
        default=SimulationStatus.PENDING,
        sa_type=enum_type(SimulationStatus, "v2_simulation_status"),
    )
    modal_call_id: str | None = Field(default=None, max_length=255)
    error_message: str | None = None
    result: dict[str, Any] | None = Field(
        default=None, sa_type=sa.JSON(none_as_null=True)
    )
    started_at: datetime | None = Field(
        default=None,
        sa_type=sa.DateTime(timezone=True),
    )
    completed_at: datetime | None = Field(
        default=None,
        sa_type=sa.DateTime(timezone=True),
    )
