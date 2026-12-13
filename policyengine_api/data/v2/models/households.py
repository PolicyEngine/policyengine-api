"""Canonical SQLModel tables for v2 households and household jobs."""

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any
from uuid import UUID

import sqlalchemy as sa
from sqlmodel import Field, Relationship

from policyengine_api.data.v2.models.base import TimestampedModel, enum_type
from policyengine_api.data.v2.models.policies import Dynamic, Policy

if TYPE_CHECKING:
    from policyengine_api.data.v2.models.associations import UserHouseholdAssociation
    from policyengine_api.data.v2.models.household_mappings import (
        LegacyHouseholdMapping,
    )
    from policyengine_api.data.v2.models.reports import Report
    from policyengine_api.data.v2.models.simulations import Simulation


class HouseholdJobStatus(StrEnum):
    """Lifecycle state of a household calculation job."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Household(TimestampedModel, table=True):
    """Immutable household input, stored once per canonicalization version and hash.

    ``content_hash`` is the SHA-256 of the canonical document, so saving the same
    household again finds the existing row. Households that simulations, reports
    or saved links use cannot be deleted.
    """

    __tablename__ = "households"
    __table_args__ = (
        sa.UniqueConstraint(
            "id",
            "country_id",
            name="uq_households_id_country",
        ),
        sa.UniqueConstraint(
            "canonicalization_version",
            "content_hash",
            name="uq_households_canonicalization_content_hash",
        ),
        sa.CheckConstraint(
            "default_year IS NULL OR default_year BETWEEN 1900 AND 2200",
            name="ck_households_default_year",
        ),
        sa.CheckConstraint(
            "canonicalization_version > 0",
            name="ck_households_canonicalization_version",
        ),
        sa.CheckConstraint(
            "length(content_hash) = 64",
            name="ck_households_content_hash_length",
        ),
        sa.Index(
            "ix_households_country_default_year_created_id",
            "country_id",
            "default_year",
            "created_at",
            "id",
        ),
    )

    country_id: str = Field(
        max_length=2,
        foreign_key="countries.id",
        ondelete="RESTRICT",
    )
    default_year: int | None = None
    household_data: dict[str, Any] = Field(
        sa_type=sa.JSON().with_variant(sa.dialects.postgresql.JSONB(), "postgresql")
    )
    canonicalization_version: int
    content_hash: str = Field(max_length=64)

    simulations: list["Simulation"] = Relationship(back_populates="household")
    reports: list["Report"] = Relationship(back_populates="household")
    user_associations: list["UserHouseholdAssociation"] = Relationship(
        back_populates="household",
    )
    legacy_mappings: list["LegacyHouseholdMapping"] = Relationship(
        back_populates="household"
    )


class HouseholdJob(TimestampedModel, table=True):
    """One calculation of one household for one year under one policy.

    The household is a stored one, ``household_id``, or the situation a
    ``/calculate`` caller sent, ``household_situation``, which no
    ``households`` row holds; a job has exactly one of the two. The policy is
    a stored one, ``policy_id``, or, only with a situation, the parameter
    values sent with it, ``policy_parameter_values`` (each parameter's values
    by period); with neither, the job calculates current law. This model
    writes an absent document as SQL NULL, not JSON ``null``. ``request_data``
    holds the calculation's options, such as axes. The job records the
    catalog version and .py version it ran on, its Modal call, and its status
    and result or error. The simulation service writes the job and API v1 the
    rows it names; each service writes only its own tables, and the foreign
    keys between them stay. The job's household and catalog version can't be
    deleted while it exists; deleting its policy or dynamic keeps the job but
    clears the reference.
    """

    __tablename__ = "household_jobs"
    __table_args__ = (
        sa.CheckConstraint(
            "year BETWEEN 1900 AND 2200",
            name="ck_household_jobs_year",
        ),
        sa.CheckConstraint(
            "status NOT IN ('succeeded', 'failed') OR completed_at IS NOT NULL",
            name="ck_household_jobs_terminal_completion",
        ),
        # Written without <>: PostgreSQL prints "(a IS NULL) <> (b IS NULL)"
        # with no outer parentheses, and reflection then strips the first
        # and last one, which leaves a condition that doesn't parse.
        sa.CheckConstraint(
            "(household_id IS NULL AND household_situation IS NOT NULL) "
            "OR (household_id IS NOT NULL AND household_situation IS NULL)",
            name="ck_household_jobs_one_household_source",
        ),
        # json_typeof is PostgreSQL's; SQLite, which only the unit tests' copy
        # of the schema uses, has no such function and creates no such check.
        sa.CheckConstraint(
            "household_situation IS NULL "
            "OR json_typeof(household_situation) = 'object'",
            name="ck_household_jobs_household_situation_object",
        ).ddl_if(dialect="postgresql"),
        sa.CheckConstraint(
            "policy_parameter_values IS NULL "
            "OR (household_situation IS NOT NULL AND policy_id IS NULL)",
            name="ck_household_jobs_inline_policy",
        ),
        sa.Index("ix_household_jobs_status_created_at", "status", "created_at"),
    )

    country: str = Field(max_length=16)
    household_id: UUID | None = Field(
        default=None,
        foreign_key="households.id",
        ondelete="RESTRICT",
        index=True,
    )
    household_situation: dict[str, Any] | None = Field(
        default=None, sa_type=sa.JSON(none_as_null=True)
    )
    policy_parameter_values: dict[str, Any] | None = Field(
        default=None, sa_type=sa.JSON(none_as_null=True)
    )
    year: int
    request_data: dict[str, Any] = Field(sa_type=sa.JSON)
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
    country_package_version: str = Field(max_length=128)
    policyengine_version: str = Field(max_length=128)
    status: HouseholdJobStatus = Field(
        default=HouseholdJobStatus.PENDING,
        sa_type=enum_type(HouseholdJobStatus, "v2_household_job_status"),
    )
    modal_call_id: str | None = Field(default=None, max_length=255)
    error_message: str | None = None
    result: dict[str, Any] | None = Field(default=None, sa_type=sa.JSON)
    started_at: datetime | None = Field(
        default=None,
        sa_type=sa.DateTime(timezone=True),
    )
    completed_at: datetime | None = Field(
        default=None,
        sa_type=sa.DateTime(timezone=True),
    )

    policy: Policy | None = Relationship(back_populates="household_jobs")
    dynamic: Dynamic | None = Relationship(back_populates="household_jobs")
