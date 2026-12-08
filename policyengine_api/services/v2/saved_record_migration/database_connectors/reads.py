"""Reads of saved records holding only an API v1 reference, for the migration.

Each read selects one kind's rows that hold an API v1 reference and no
API v2 reference, in the given countries and, optionally, of the
given owners, oldest first, up to ``limit`` rows (all without one).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlmodel import col

from policyengine_api.data.v2.models import (
    BudgetSummary,
    Household,
    Report,
    ReportRun,
    ReportRunStatus,
    UserHouseholdAssociation,
    UserPolicy,
    UserReportAssociation,
    UserSimulationAssociation,
)
from policyengine_api.services.v2.saved_record_migration.types import (
    MigratedReportRun,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

    from sqlalchemy.sql import Select
    from sqlmodel import Session


def _pending(
    statement: Select[Any],
    model: type[Any],
    *,
    country_ids: Sequence[str],
    user_ids: Sequence[UUID] | None,
    limit: int | None,
) -> Select[Any]:
    statement = statement.where(col(model.country_id).in_(list(country_ids)))
    if user_ids is not None:
        statement = statement.where(col(model.user_id).in_(list(user_ids)))
    return statement.order_by(col(model.created_at), col(model.id)).limit(limit)


def read_saved_reforms_holding_only_v1_policies(
    session: Session,
    *,
    country_ids: Sequence[str],
    user_ids: Sequence[UUID] | None,
    limit: int | None,
) -> list[UserPolicy]:
    """Return saved reforms with an API v1 policy and no API v2 policy."""
    statement = select(UserPolicy).where(
        col(UserPolicy.policy_id).is_(None),
        col(UserPolicy.legacy_policy_id).is_not(None),
    )
    return list(
        session.scalars(
            _pending(
                statement,
                UserPolicy,
                country_ids=country_ids,
                user_ids=user_ids,
                limit=limit,
            )
        )
    )


def read_saved_reports_holding_only_v1_reports(
    session: Session,
    *,
    country_ids: Sequence[str],
    user_ids: Sequence[UUID] | None,
    limit: int | None,
) -> list[UserReportAssociation]:
    """Return saved reports with an API v1 report output and no API v2 report.

    Only users' associations: a team report, which has no user, names an
    API v2 report.
    """
    statement = select(UserReportAssociation).where(
        col(UserReportAssociation.report_id).is_(None),
        col(UserReportAssociation.legacy_report_id).is_not(None),
        col(UserReportAssociation.user_id).is_not(None),
    )
    return list(
        session.scalars(
            _pending(
                statement,
                UserReportAssociation,
                country_ids=country_ids,
                user_ids=user_ids,
                limit=limit,
            )
        )
    )


def read_saved_households_holding_only_v1_households(
    session: Session,
    *,
    country_ids: Sequence[str],
    user_ids: Sequence[UUID] | None,
    limit: int | None,
) -> list[UserHouseholdAssociation]:
    """Return saved households with an API v1 household and no API v2 household."""
    statement = select(UserHouseholdAssociation).where(
        col(UserHouseholdAssociation.household_id).is_(None),
        col(UserHouseholdAssociation.legacy_household_id).is_not(None),
    )
    return list(
        session.scalars(
            _pending(
                statement,
                UserHouseholdAssociation,
                country_ids=country_ids,
                user_ids=user_ids,
                limit=limit,
            )
        )
    )


def read_saved_simulations_holding_only_v1_simulations(
    session: Session,
    *,
    country_ids: Sequence[str],
    user_ids: Sequence[UUID] | None,
    limit: int | None,
) -> list[UserSimulationAssociation]:
    """Return saved simulations with an API v1 simulation and no API v2 simulation."""
    statement = select(UserSimulationAssociation).where(
        col(UserSimulationAssociation.simulation_id).is_(None),
        col(UserSimulationAssociation.legacy_simulation_id).is_not(None),
    )
    return list(
        session.scalars(
            _pending(
                statement,
                UserSimulationAssociation,
                country_ids=country_ids,
                user_ids=user_ids,
                limit=limit,
            )
        )
    )


def read_household_default_year(session: Session, household_id: UUID) -> int | None:
    """Return the year a stored household calculates, or None without one."""
    return session.scalar(
        select(col(Household.default_year)).where(col(Household.id) == household_id)
    )


def read_migrated_economy_report_runs(
    session: Session,
    *,
    country_ids: Sequence[str],
    user_ids: Sequence[UUID] | None,
    limit: int,
) -> list[MigratedReportRun]:
    """Return up to ``limit`` migrated economy reports and their newest successful runs.

    A migrated saved report holds both its API v1 report output and its report;
    each pair is returned once, ordered by report ID, which is random. A
    budget window and a household report are left out, and so is a report
    with no successful run.
    """
    statement = (
        select(
            col(UserReportAssociation.country_id),
            col(UserReportAssociation.legacy_report_id),
            col(UserReportAssociation.report_id),
            col(ReportRun.id),
            col(ReportRun.country_package_version),
        )
        .join(Report, col(Report.id) == col(UserReportAssociation.report_id))
        .join(ReportRun, col(ReportRun.report_id) == col(Report.id))
        .where(
            col(UserReportAssociation.legacy_report_id).is_not(None),
            col(UserReportAssociation.country_id).in_(list(country_ids)),
            col(Report.type) == "economy",
            col(Report.budget_window_size).is_(None),
            col(ReportRun.status) == ReportRunStatus.SUCCEEDED,
            col(ReportRun.budget_window_run_id).is_(None),
        )
        .order_by(
            col(UserReportAssociation.report_id),
            col(UserReportAssociation.legacy_report_id),
            col(ReportRun.completed_at).desc(),
            col(ReportRun.id),
        )
    )
    if user_ids is not None:
        statement = statement.where(
            col(UserReportAssociation.user_id).in_(list(user_ids))
        )
    runs: dict[tuple[int, UUID], MigratedReportRun] = {}
    for row in session.execute(statement):
        key = (row.legacy_report_id, row.report_id)
        if key in runs:
            continue
        if len(runs) == limit:
            break
        runs[key] = MigratedReportRun(
            country_id=row.country_id,
            legacy_report_id=row.legacy_report_id,
            report_id=row.report_id,
            report_run_id=row.id,
            country_package_version=row.country_package_version,
        )
    return list(runs.values())


def read_budget_summary_rows(
    session: Session, report_run_id: UUID
) -> tuple[BudgetSummary, ...]:
    """Return a report run's budget summary rows."""
    return tuple(
        session.scalars(
            select(BudgetSummary).where(
                col(BudgetSummary.report_run_id) == report_run_id
            )
        )
    )
