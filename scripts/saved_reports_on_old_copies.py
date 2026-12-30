"""The saved reports whose report uses an old policy copy, as API v2 stores them.

An *old copy* is an API v2 policy that names an old UK parameter path
(``scripts/stored_policy_paths.py``). A report uses its own policy and its two
simulations' policies. A saved report is a row of ``user_report_associations``
that names the report; one report is shared by everyone who asked for the same
definition. ``rewrite_stored_policies.py paths`` reads them here, to list them
and to move those whose report has no run (``scripts/saved_report_moves.py``).
A report's definition is read as the simulation service would find or create
it on the running .py version's catalog. Every function here only reads.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased
from sqlmodel import col

from policyengine_api.data.v2.models import (
    BudgetWindowRun,
    Dataset,
    Region,
    Report,
    ReportRun,
    ReportRunStatus,
    Simulation,
    UserReportAssociation,
)
from policyengine_api.services.v2.saved_record_migration.types import (
    ApiV2ReportDefinition,
    ApiV2ReportKind,
    PolicySide,
)

if TYPE_CHECKING:
    from collections.abc import Collection
    from uuid import UUID

    from sqlalchemy.engine import Row
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

# Why a report's definition can't be sent again as ``ApiV2ReportDefinition``,
# which names no SPM selection and no dataset: the simulation service uses the
# running catalog's region of the report's region code, and that region's own
# dataset. A report without a region, or whose region code the running catalog
# lacks, is ``region_missing``; one whose dataset isn't, by name, the running
# catalog's region's own is ``dataset_not_the_regions_own``.
SPM_SELECTION = "spm_selection"
OTHER_DATASET = "dataset_not_the_regions_own"
NO_REGION = "region_missing"
NO_SIMULATION = "simulation_missing"


@dataclass(frozen=True)
class RunCounts:
    """How many rows of ``report_runs`` and ``budget_window_runs`` name a report.

    ``failed_runs`` counts those of both that failed.
    """

    report_runs: int = 0
    budget_window_runs: int = 0
    failed_runs: int = 0

    @property
    def has_runs(self) -> bool:
        """Whether the report has any run, finished or not."""
        return self.report_runs + self.budget_window_runs > 0

    @property
    def every_run_failed(self) -> bool:
        """Whether the report has runs, and each of them failed."""
        return self.has_runs and (
            self.failed_runs == self.report_runs + self.budget_window_runs
        )


@dataclass(frozen=True)
class SavedReport:
    """A saved report, and who owns it: a user, or the server that created it."""

    id: UUID
    report_id: UUID
    user_id: UUID | None
    created_by_client_id: str | None


@dataclass(frozen=True)
class ReportOnOldCopies:
    """A report that uses old copies, its runs, its saved reports and its definition.

    ``old_policy_ids`` are the old copies it uses. ``definition`` is what
    ``POST /reports/without-run`` would be sent to find or create it, or None
    when that can't be sent, with the reason in ``not_rebuilt``.
    """

    id: UUID
    old_policy_ids: tuple[UUID, ...]
    runs: RunCounts
    saved_reports: tuple[SavedReport, ...]
    definition: ApiV2ReportDefinition | None
    not_rebuilt: str | None


def run_counts(session: Session, report_ids: Collection[UUID]) -> dict[UUID, RunCounts]:
    """Count each report's runs of either kind, and those that failed, by its ID.

    A report without runs isn't in the result.
    """
    counts: dict[UUID, dict[str, int]] = {}
    for name, model in (
        ("report_runs", ReportRun),
        ("budget_window_runs", BudgetWindowRun),
    ):
        statement = (
            select(
                col(model.report_id),
                func.count(),
                func.count().filter(col(model.status) == ReportRunStatus.FAILED),
            )
            .where(col(model.report_id).in_(report_ids))
            .group_by(col(model.report_id))
        )
        for report_id, runs, failed_runs in session.execute(statement).tuples():
            report_counts = counts.setdefault(report_id, {"failed_runs": 0})
            report_counts[name] = runs
            report_counts["failed_runs"] += failed_runs
    return {report_id: RunCounts(**named) for report_id, named in counts.items()}


def saved_reports_naming(
    session: Session, report_ids: Collection[UUID]
) -> dict[UUID, list[SavedReport]]:
    """Return the saved reports that name each of these reports, by report ID."""
    statement = (
        select(
            col(UserReportAssociation.id),
            col(UserReportAssociation.report_id),
            col(UserReportAssociation.user_id),
            col(UserReportAssociation.created_by_client_id),
        )
        .where(col(UserReportAssociation.report_id).in_(report_ids))
        .order_by(col(UserReportAssociation.id))
    )
    saved: dict[UUID, list[SavedReport]] = {}
    for row in session.execute(statement).tuples():
        saved.setdefault(row[1], []).append(SavedReport(*row))
    return saved


def _side(policy_id: UUID | None, dynamic_id: UUID | None) -> PolicySide:
    return PolicySide(policy_id=policy_id, dynamic_id=dynamic_id)


def _definition(row: Row[Any]) -> tuple[ApiV2ReportDefinition | None, str | None]:
    """Return a report's definition as ``ApiV2ReportDefinition``, or why it can't be.

    Each side is its simulation's policy and dynamic. ``reports.inputs`` holds
    the report's SPM selection, if any, and nothing else of its definition.
    """
    if (row.inputs or {}).get("spm") is not None:
        return None, SPM_SELECTION
    kind = ApiV2ReportKind(row.type)
    if row.baseline_simulation_id is None or (
        row.reform_simulation_id is None and kind is not ApiV2ReportKind.HOUSEHOLD
    ):
        return None, NO_SIMULATION
    baseline = _side(row.baseline_policy_id, row.baseline_dynamic_id)
    reform = (
        None
        if row.reform_simulation_id is None
        else _side(row.reform_policy_id, row.reform_dynamic_id)
    )
    if kind is ApiV2ReportKind.HOUSEHOLD:
        return ApiV2ReportDefinition(
            country_id=row.country,
            kind=kind,
            baseline=baseline,
            reform=reform,
            year=None,
            region_code=None,
            budget_window_size=None,
            household_id=row.household_id,
        ), None
    if row.region_code is None or row.running_region_code is None:
        return None, NO_REGION
    if row.dataset_name is None or row.dataset_name != row.running_dataset_name:
        return None, OTHER_DATASET
    return ApiV2ReportDefinition(
        country_id=row.country,
        kind=kind,
        baseline=baseline,
        reform=reform,
        year=row.year,
        region_code=row.region_code,
        budget_window_size=row.budget_window_size,
        household_id=None,
    ), None


def reports_on_old_copies(
    v2_sessions: sessionmaker[Session],
    old_policy_ids: Collection[UUID],
    running_version_id: UUID,
) -> list[ReportOnOldCopies]:
    """Return every report that uses one of these old copies, by report ID.

    ``running_version_id`` is the running catalog version's, whose region and
    dataset a definition sent again would get.
    """
    if not old_policy_ids:
        return []
    baseline, reform = aliased(Simulation), aliased(Simulation)
    running_region = aliased(Region)
    report_dataset, running_dataset = aliased(Dataset), aliased(Dataset)
    statement = (
        select(
            col(Report.id),
            col(Report.policy_id),
            col(Report.type),
            col(Report.country),
            col(Report.year),
            col(Report.budget_window_size),
            col(Report.household_id),
            col(Report.inputs),
            col(Report.baseline_simulation_id),
            col(Report.reform_simulation_id),
            col(Region.code).label("region_code"),
            col(report_dataset.name).label("dataset_name"),
            col(running_region.code).label("running_region_code"),
            col(running_dataset.name).label("running_dataset_name"),
            col(baseline.policy_id).label("baseline_policy_id"),
            col(baseline.dynamic_id).label("baseline_dynamic_id"),
            col(reform.policy_id).label("reform_policy_id"),
            col(reform.dynamic_id).label("reform_dynamic_id"),
        )
        .outerjoin(Region, col(Region.id) == col(Report.region_id))
        .outerjoin(report_dataset, col(report_dataset.id) == col(Report.dataset_id))
        .outerjoin(
            running_region,
            and_(
                col(running_region.code) == col(Region.code),
                col(running_region.tax_benefit_model_version_id) == running_version_id,
            ),
        )
        .outerjoin(
            running_dataset,
            col(running_dataset.id) == col(running_region.default_dataset_id),
        )
        .outerjoin(baseline, col(baseline.id) == col(Report.baseline_simulation_id))
        .outerjoin(reform, col(reform.id) == col(Report.reform_simulation_id))
        .where(
            or_(
                col(Report.policy_id).in_(old_policy_ids),
                col(baseline.policy_id).in_(old_policy_ids),
                col(reform.policy_id).in_(old_policy_ids),
            )
        )
        .order_by(col(Report.id))
    )
    with v2_sessions() as session:
        rows = session.execute(statement).all()
        report_ids = [row.id for row in rows]
        counts = run_counts(session, report_ids)
        saved = saved_reports_naming(session, report_ids)
    reports = []
    for row in rows:
        named = {row.policy_id, row.baseline_policy_id, row.reform_policy_id}
        definition, not_rebuilt = _definition(row)
        reports.append(
            ReportOnOldCopies(
                id=row.id,
                old_policy_ids=tuple(
                    sorted(named.intersection(old_policy_ids), key=str)
                ),
                runs=counts.get(row.id, RunCounts()),
                saved_reports=tuple(saved.get(row.id, ())),
                definition=definition,
                not_rebuilt=not_rebuilt,
            )
        )
    return reports
