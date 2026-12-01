"""Declarative mappings for the existing API v1 schema.

These mappings describe the legacy tables; importing this module never emits
DDL. Alembic is the only schema-management entrypoint.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    CHAR,
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.mysql import LONGTEXT, TINYINT
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class V1Base(DeclarativeBase):
    """Declarative base whose metadata is the v1 schema Alembic compares against."""


class Household(V1Base):
    """A saved v1 household input, with its JSON hash and country package version."""

    __tablename__ = "household"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    country_id: Mapped[str] = mapped_column(String(3))
    label: Mapped[str | None] = mapped_column(String(255))
    api_version: Mapped[str] = mapped_column(String(255))
    household_json: Mapped[Any] = mapped_column(JSON)
    household_hash: Mapped[str] = mapped_column(String(255))


class HouseholdMirrorEvent(V1Base):
    """Durable input for copying one committed v1 household into v2."""

    __tablename__ = "household_mirror_events"
    __table_args__ = (
        UniqueConstraint(
            "country_id",
            "legacy_household_id",
            name="uq_household_mirror_events_country_legacy",
        ),
        CheckConstraint(
            "country_id IN ('us', 'uk')",
            name="ck_household_mirror_events_country",
        ),
        CheckConstraint(
            "payload_schema_version > 0",
            name="ck_household_mirror_events_payload_schema_version",
        ),
        CheckConstraint(
            "length(source_fingerprint_sha256) = 64",
            name="ck_household_mirror_events_fingerprint_length",
        ),
        Index(
            "ix_household_mirror_events_pending_source",
            "country_id",
            "legacy_household_id",
            "processed_at",
        ),
        Index(
            "ix_household_mirror_events_pending_age",
            "processed_at",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    country_id: Mapped[str] = mapped_column(String(3))
    legacy_household_id: Mapped[int] = mapped_column(Integer)
    payload_schema_version: Mapped[int] = mapped_column(SmallInteger)
    payload_json: Mapped[Any] = mapped_column(JSON)
    source_fingerprint_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime)


class ComputedHousehold(V1Base):
    """A legacy cached household calculation, keyed by household, policy and country.

    Mapped so Alembic sees the table; the API no longer reads or writes it.
    """

    __tablename__ = "computed_household"
    household_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    policy_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    country_id: Mapped[str] = mapped_column(String(3), primary_key=True)
    api_version: Mapped[str] = mapped_column(String(10))
    computed_household_json: Mapped[Any] = mapped_column(JSON)
    status: Mapped[str | None] = mapped_column(String(32))


class Policy(V1Base):
    """A saved v1 policy reform, identified within a country by its id and JSON hash."""

    __tablename__ = "policy"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    country_id: Mapped[str] = mapped_column(String(3), primary_key=True)
    label: Mapped[str | None] = mapped_column(String(255))
    api_version: Mapped[str] = mapped_column(String(10))
    policy_json: Mapped[Any] = mapped_column(JSON)
    policy_hash: Mapped[str] = mapped_column(String(255), primary_key=True)


class Economy(V1Base):
    """A legacy cached economy-wide result for one policy and options hash.

    Mapped so Alembic sees the table; the API no longer reads or writes it.
    """

    __tablename__ = "economy"
    economy_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True
    )
    policy_id: Mapped[int]
    country_id: Mapped[str] = mapped_column(String(3))
    region: Mapped[str | None] = mapped_column(String(32))
    time_period: Mapped[str | None] = mapped_column(String(32))
    options_json: Mapped[Any] = mapped_column(JSON)
    options_hash: Mapped[str] = mapped_column(String(255))
    api_version: Mapped[str] = mapped_column(String(10))
    economy_json: Mapped[Any | None] = mapped_column(JSON(none_as_null=True))
    status: Mapped[str] = mapped_column(String(32))
    message: Mapped[str | None] = mapped_column(String(255))


class ReformImpact(V1Base):
    """A cached economy comparison of a reform against a baseline, with its job status.

    Rows are keyed by policies, region, dataset, time period, options hash and
    API version, and record the simulation execution that computes them.
    """

    __tablename__ = "reform_impact"
    reform_impact_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True
    )
    baseline_policy_id: Mapped[int]
    reform_policy_id: Mapped[int]
    country_id: Mapped[str] = mapped_column(String(3))
    region: Mapped[str] = mapped_column(String(32))
    dataset: Mapped[str] = mapped_column(String(255))
    time_period: Mapped[str] = mapped_column(String(32))
    options_json: Mapped[Any | None] = mapped_column(JSON(none_as_null=True))
    options_hash: Mapped[str | None] = mapped_column(String(255))
    api_version: Mapped[str] = mapped_column(String(10))
    reform_impact_json: Mapped[Any] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(32))
    message: Mapped[str | None] = mapped_column(String(255))
    start_time: Mapped[datetime | None] = mapped_column(DateTime)
    end_time: Mapped[datetime | None] = mapped_column(DateTime)
    execution_id: Mapped[str] = mapped_column(String(255))


class Analysis(V1Base):
    """A legacy AI-analysis prompt and its generated text.

    Mapped so Alembic sees the table; the API no longer reads or writes it.
    """

    __tablename__ = "analysis"
    prompt_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True
    )
    prompt: Mapped[str] = mapped_column(Text().with_variant(LONGTEXT(), "mysql"))
    analysis: Mapped[str | None] = mapped_column(
        Text().with_variant(LONGTEXT(), "mysql")
    )
    status: Mapped[str] = mapped_column(String(32))


class UserPolicy(V1Base):
    """A user's saved reform/baseline pair and how they set it up.

    ``mirror_revision`` increases on every change so v2 mirroring applies
    events in order.
    """

    __tablename__ = "user_policies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    country_id: Mapped[str] = mapped_column(String(3))
    reform_id: Mapped[int]
    reform_label: Mapped[str | None] = mapped_column(String(255))
    baseline_id: Mapped[int]
    baseline_label: Mapped[str | None] = mapped_column(String(255))
    user_id: Mapped[str] = mapped_column(String(255))
    year: Mapped[str] = mapped_column(String(32))
    geography: Mapped[str] = mapped_column(String(255))
    dataset: Mapped[str | None] = mapped_column(String(255))
    number_of_provisions: Mapped[int]
    api_version: Mapped[str] = mapped_column(String(32))
    added_date: Mapped[int] = mapped_column(BigInteger)
    updated_date: Mapped[int] = mapped_column(BigInteger)
    budgetary_impact: Mapped[str | None] = mapped_column(String(255))
    type: Mapped[str | None] = mapped_column(String(255))
    mirror_revision: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )


class UserPolicyMirrorEvent(V1Base):
    """Ordered, durable input for synchronous saved-policy mirroring."""

    __tablename__ = "user_policy_mirror_events"
    __table_args__ = (
        UniqueConstraint(
            "country_id",
            "legacy_user_policy_id",
            "source_revision",
            name="uq_user_policy_mirror_events_source_revision",
        ),
        CheckConstraint(
            "source_revision > 0",
            name="ck_user_policy_mirror_events_source_revision",
        ),
        CheckConstraint(
            "event_type IN ('create', 'update')",
            name="ck_user_policy_mirror_events_event_type",
        ),
        CheckConstraint(
            "payload_schema_version > 0",
            name="ck_user_policy_mirror_events_payload_schema_version",
        ),
        CheckConstraint(
            "length(source_fingerprint_sha256) = 64",
            name="ck_user_policy_mirror_events_fingerprint_length",
        ),
        Index(
            "ix_user_policy_mirror_events_pending_source",
            "country_id",
            "legacy_user_policy_id",
            "processed_at",
            "source_revision",
        ),
        Index(
            "ix_user_policy_mirror_events_pending_age",
            "processed_at",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    country_id: Mapped[str] = mapped_column(String(3))
    legacy_user_policy_id: Mapped[int] = mapped_column(Integer)
    source_revision: Mapped[int] = mapped_column(BigInteger)
    event_type: Mapped[str] = mapped_column(String(16))
    payload_schema_version: Mapped[int] = mapped_column(SmallInteger)
    payload_json: Mapped[Any] = mapped_column(JSON)
    source_fingerprint_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime)


class UserProfile(V1Base):
    """A user's profile, unique by Auth0 id and by username when one is set."""

    __tablename__ = "user_profiles"
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    auth0_id: Mapped[str] = mapped_column(String(255), unique=True)
    username: Mapped[str | None] = mapped_column(String(255), unique=True)
    primary_country: Mapped[str] = mapped_column(String(3))
    user_since: Mapped[int] = mapped_column(BigInteger)


LEGACY_SIMULATION_VERSION_LENGTH = 10


class Simulation(V1Base):
    """A v1 simulation of one policy on a household or geography population.

    Holds the latest output inline, plus pointers to its active and latest
    successful runs in ``simulation_runs``.
    """

    __tablename__ = "simulations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    country_id: Mapped[str] = mapped_column(String(3))
    api_version: Mapped[str] = mapped_column(String(LEGACY_SIMULATION_VERSION_LENGTH))
    population_id: Mapped[str] = mapped_column(String(255))
    population_type: Mapped[str] = mapped_column(String(50))
    policy_id: Mapped[int]
    status: Mapped[str] = mapped_column(String(32), server_default=text("'pending'"))
    output: Mapped[Any | None] = mapped_column(JSON(none_as_null=True))
    output_verification: Mapped[dict[str, str] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    error_message: Mapped[str | None] = mapped_column(Text)
    simulation_spec_json: Mapped[Any | None] = mapped_column(JSON(none_as_null=True))
    simulation_spec_schema_version: Mapped[int | None]
    active_run_id: Mapped[str | None] = mapped_column(CHAR(36))
    latest_successful_run_id: Mapped[str | None] = mapped_column(CHAR(36))


class ReportOutput(V1Base):
    """A v1 report comparing one or two simulations, with its latest output inline.

    Also stores the report spec and pointers to its active and latest
    successful runs in ``report_output_runs``.
    """

    __tablename__ = "report_outputs"
    __table_args__ = (
        UniqueConstraint("creation_key", name="uq_report_outputs_creation_key"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    country_id: Mapped[str] = mapped_column(String(3))
    simulation_1_id: Mapped[int]
    simulation_2_id: Mapped[int | None]
    api_version: Mapped[str] = mapped_column(String(10))
    # New rows reserve their lookup identity. Historical rows retain their IDs.
    creation_key: Mapped[str | None] = mapped_column(CHAR(64))
    status: Mapped[str] = mapped_column(String(32), server_default=text("'pending'"))
    output: Mapped[Any | None] = mapped_column(JSON(none_as_null=True))
    output_verification: Mapped[dict[str, str] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    error_message: Mapped[str | None] = mapped_column(Text)
    year: Mapped[str | None] = mapped_column(String(255), server_default=text("'2025'"))
    report_kind: Mapped[str | None] = mapped_column(String(64))
    report_spec_json: Mapped[Any | None] = mapped_column(JSON(none_as_null=True))
    report_spec_schema_version: Mapped[int | None]
    report_spec_status: Mapped[str | None] = mapped_column(String(32))
    active_run_id: Mapped[str | None] = mapped_column(CHAR(36))
    latest_successful_run_id: Mapped[str | None] = mapped_column(CHAR(36))


class ReportOutputRun(V1Base):
    """One numbered execution of a report output, with the versions it ran against."""

    __tablename__ = "report_output_runs"
    __table_args__ = (
        UniqueConstraint(
            "report_output_id",
            "run_sequence",
            name="report_output_run_sequence_idx",
        ),
    )
    id: Mapped[str] = mapped_column(CHAR(36), primary_key=True)
    report_output_id: Mapped[int]
    run_sequence: Mapped[int]
    status: Mapped[str] = mapped_column(String(32))
    output: Mapped[Any | None] = mapped_column(JSON(none_as_null=True))
    error_message: Mapped[str | None] = mapped_column(Text)
    trigger_type: Mapped[str] = mapped_column(String(32))
    requested_at: Mapped[datetime | None] = mapped_column(DateTime)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    source_run_id: Mapped[str | None] = mapped_column(CHAR(36))
    report_spec_snapshot_json: Mapped[Any | None] = mapped_column(
        JSON(none_as_null=True)
    )
    country_package_version: Mapped[str | None] = mapped_column(String(255))
    policyengine_version: Mapped[str | None] = mapped_column(String(255))
    data_version: Mapped[str | None] = mapped_column(String(255))
    runtime_app_name: Mapped[str | None] = mapped_column(String(255))
    report_cache_version: Mapped[str | None] = mapped_column(String(255))
    simulation_cache_version: Mapped[str | None] = mapped_column(String(255))
    requested_version_override: Mapped[str | None] = mapped_column(String(255))
    resolved_dataset: Mapped[str | None] = mapped_column(String(255))
    resolved_options_hash: Mapped[str | None] = mapped_column(String(255))


class SimulationRun(V1Base):
    """One numbered execution of a simulation, possibly as an input to a report run."""

    __tablename__ = "simulation_runs"
    __table_args__ = (
        UniqueConstraint(
            "simulation_id",
            "run_sequence",
            name="simulation_run_sequence_idx",
        ),
    )
    id: Mapped[str] = mapped_column(CHAR(36), primary_key=True)
    simulation_id: Mapped[int]
    report_output_run_id: Mapped[str | None] = mapped_column(CHAR(36))
    input_position: Mapped[int | None] = mapped_column(
        Integer().with_variant(TINYINT(), "mysql")
    )
    run_sequence: Mapped[int]
    status: Mapped[str] = mapped_column(String(32))
    output: Mapped[Any | None] = mapped_column(JSON(none_as_null=True))
    error_message: Mapped[str | None] = mapped_column(Text)
    trigger_type: Mapped[str] = mapped_column(String(32))
    requested_at: Mapped[datetime | None] = mapped_column(DateTime)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    source_run_id: Mapped[str | None] = mapped_column(CHAR(36))
    simulation_spec_snapshot_json: Mapped[Any | None] = mapped_column(
        JSON(none_as_null=True)
    )
    country_package_version: Mapped[str | None] = mapped_column(String(255))
    policyengine_version: Mapped[str | None] = mapped_column(String(255))
    data_version: Mapped[str | None] = mapped_column(String(255))
    runtime_app_name: Mapped[str | None] = mapped_column(String(255))
    simulation_cache_version: Mapped[str | None] = mapped_column(String(255))


class LegacyReportOutputAlias(V1Base):
    """Redirect from a duplicate legacy report output id to its canonical one."""

    __tablename__ = "legacy_report_output_aliases"
    legacy_report_output_id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=False,
    )
    canonical_report_output_id: Mapped[int]
