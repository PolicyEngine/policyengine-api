"""Give saved reports that have never been calculated a report on the new copies.

``rewrite_stored_policies.py paths`` gives an old copy's API v1 policies a new
API v2 copy and leaves every report on the old one: a report's policies are
part of the key the simulation service finds it by, and a calculated report
keeps its results. A saved report (``user_report_associations``) whose report
has no run has no results to keep. ``move_saved_reports_without_runs`` gives
it the report that the simulation service finds or creates, through
``POST /reports/without-run``, which starts no run, for the same definition
with each old copy replaced by its new copy. Only the saved report's
``report_id`` changes, so its ID and links stay. The old report stays too.

An old copy's new copy is the policy on the running .py version's catalog
whose values, under their current names, are the old copy's: the copy that
this run, or an earlier one, made or found for the old copy's API v1
policies. So a moved report calculates what the old one would have, and a run
moves what an earlier one couldn't. A dry run, which stores no copy, names
instead the API v1 policies whose new copy would replace it.

A saved report whose report uses an old copy is left, and listed with one of
these reasons, when its report:

- ``every_run_failed``: has runs, which all failed. It keeps its report;
- ``definition_not_rebuilt``: can't be sent again as an
  ``ApiV2ReportDefinition`` (``scripts/saved_reports_on_old_copies.py``);
- ``no_new_copy``: uses an old copy whose values no policy on the running
  catalog has under current names, or ``several_new_copies``: more than one;
- ``failed``: the simulation service didn't give a report, or the saved
  report couldn't be written;
- ``changed_since``: was calculated, or the saved report changed or was
  deleted, after the run read it.

A saved report whose report has a run that didn't fail keeps it, unlisted.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import col

from policyengine_api.data.v2.models import (
    Parameter,
    ParameterValue,
    Policy,
    UserReportAssociation,
)
from policyengine_api.dynamic_parameters import canonical_parameter_name
from policyengine_api.services.v2.policies.database_connectors.reads import (
    read_policy_catalog,
)
from policyengine_api.services.v2.saved_record_migration.validators import (
    ReportSubmissionRefusedError,
    ReportSubmissionUnavailableError,
)
from policyengine_api.services.v2.simulation_service.types import (
    SimulationServiceUnavailableError,
)
from scripts.migrate_saved_records_to_api_v2 import (
    MissingSettingError,
    report_submitter_from_environment,
)
from scripts.saved_reports_on_old_copies import (
    ReportOnOldCopies,
    SavedReport,
    reports_on_old_copies,
    run_counts,
)
from scripts.stored_policy_paths import (
    UK,
    CopyMapping,
    copies_values,
    policies_with_their_copys_values,
    read_mappings,
)
from scripts.stored_row_rewrites import backed_up_transaction

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Mapping
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.libs.simulation_reports_without_runs import (
        SimulationServiceReportSubmitter,
    )
    from policyengine_api.services.v2.saved_record_migration.types import (
        ApiV2ReportDefinition,
        PolicySide,
    )
    from scripts.stored_policy_paths import PolicyDatabases, StoredOldPaths
    from scripts.stored_row_rewrites import BackupFile, RowChanges

EVERY_RUN_FAILED = "every_run_failed"
DEFINITION_NOT_REBUILT = "definition_not_rebuilt"
NO_NEW_COPY = "no_new_copy"
SEVERAL_NEW_COPIES = "several_new_copies"
FAILED = "failed"
CHANGED_SINCE = "changed_since"
# Why a definition with its old copies replaced is the report's own.
NO_SIDE_USES_IT = "no_side_uses_the_old_copy"


@dataclass(frozen=True)
class NewCopy:
    """The policy that replaces an old copy in a moved report's definition.

    ``policy_id`` is None in a dry run, when the copy isn't stored yet, and
    ``api_v1_policy_ids`` then names the API v1 policies whose new copy it is.
    """

    old_policy_id: UUID
    policy_id: UUID | None
    api_v1_policy_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class SavedReportMove:
    """A saved report that moves, or would, from its report to a new one.

    ``report_id`` is the new report: None in a dry run.
    """

    saved_report: SavedReport
    new_copies: tuple[NewCopy, ...]
    report_id: UUID | None = None


@dataclass(frozen=True)
class LeftSavedReport:
    """A saved report whose report uses an old copy and that stays on it, and why.

    ``detail`` says more for some reasons: which part of the definition can't
    be sent, the policies that have the old copy's values, or the error.
    """

    saved_report: SavedReport
    old_policy_ids: tuple[UUID, ...]
    reason: str
    detail: Any = None


@dataclass
class SavedReportOutcome:
    """What a run did with saved reports, or what a dry run says one would."""

    moved: list[SavedReportMove] = field(default_factory=list)
    left: list[LeftSavedReport] = field(default_factory=list)

    def leave(self, report: ReportOnOldCopies, reason: str, detail: Any = None) -> None:  # noqa: ANN401  # detail of any JSON type
        """Leave each of the report's saved reports, for one reason."""
        self.left.extend(
            LeftSavedReport(saved, report.old_policy_ids, reason, detail)
            for saved in report.saved_reports
        )


def _policies_with_values(
    session: Session, model_version_id: UUID, old_policy_id: UUID
) -> list[UUID]:
    """Return the catalog version's policies with the old copy's values, renamed.

    A policy's values count by their parameters' names, so policies of
    different catalog versions compare.
    """
    (old_values,) = copies_values(
        session,
        [CopyMapping(old_policy_id, None, "")],
        lambda name: canonical_parameter_name(UK, name),
    ).values()
    if not old_values:
        return []
    name, start, *_ = min(old_values, key=lambda value: (value[0], value[1]))
    candidate_ids = session.scalars(
        select(col(ParameterValue.policy_id))
        .join(Parameter, col(Parameter.id) == col(ParameterValue.parameter_id))
        .join(Policy, col(Policy.id) == col(ParameterValue.policy_id))
        .where(
            col(Policy.tax_benefit_model_version_id) == model_version_id,
            col(Parameter.name) == name,
            col(ParameterValue.start_date) == start,
        )
        .distinct()
    ).all()
    candidates = copies_values(
        session,
        [
            CopyMapping(policy_id, None, "")
            for policy_id in candidate_ids
            if policy_id is not None
        ],
        str,
    )
    return sorted(
        (
            policy_id
            for policy_id, values in candidates.items()
            if values == old_values and policy_id != old_policy_id
        ),
        key=str,
    )


def _planned_copies(
    databases: PolicyDatabases,
    stored: StoredOldPaths,
    old_policy_ids: Collection[UUID],
    copied_ids: Collection[int],
) -> dict[UUID, tuple[int, ...]]:
    """Return the API v1 policies of each old copy that a run gives a new copy.

    Only those whose old copy has their values count, since their new copy
    then has the old copy's values under current names.
    """
    mappings = read_mappings(databases.v2_sessions, UK)
    candidates = {
        policy_id: mappings[policy_id]
        for old_policy_id in old_policy_ids
        for policy_id in stored.old_copies.get(old_policy_id, ())
        if policy_id in copied_ids and policy_id in mappings
    }
    equal_ids = policies_with_their_copys_values(
        databases, UK, candidates, old_names_are_equal=True
    )
    planned: dict[UUID, tuple[int, ...]] = {}
    for policy_id in sorted(equal_ids):
        old_policy_id = candidates[policy_id].policy_id
        planned[old_policy_id] = (*planned.get(old_policy_id, ()), policy_id)
    return planned


def _new_copies(
    databases: PolicyDatabases,
    stored: StoredOldPaths,
    old_policy_ids: Collection[UUID],
    copied_ids: Collection[int] | None,
) -> dict[UUID, NewCopy | list[UUID]]:
    """Return each old copy's new copy, or the list of policies with its values.

    ``copied_ids`` holds, in a dry run, the API v1 policies that a run would
    give a new copy; a run has made its copies already, and passes None.
    """
    with databases.v2_sessions() as session:
        model_version_id = read_policy_catalog(
            session,
            UK,
            running_policyengine_version=databases.running_policyengine_version,
        ).model_version.id
        found = {
            old_policy_id: _policies_with_values(
                session, model_version_id, old_policy_id
            )
            for old_policy_id in old_policy_ids
        }
    planned = (
        {}
        if copied_ids is None
        else _planned_copies(
            databases,
            stored,
            [old_id for old_id, policy_ids in found.items() if not policy_ids],
            copied_ids,
        )
    )
    new_copies: dict[UUID, NewCopy | list[UUID]] = {}
    for old_policy_id, policy_ids in found.items():
        if len(policy_ids) == 1:
            new_copies[old_policy_id] = NewCopy(old_policy_id, policy_ids[0])
        elif not policy_ids and old_policy_id in planned:
            new_copies[old_policy_id] = NewCopy(
                old_policy_id, None, planned[old_policy_id]
            )
        else:
            new_copies[old_policy_id] = policy_ids
    return new_copies


@dataclass(frozen=True)
class _ReportMove:
    """A report whose saved reports move, with its old copies' new copies."""

    report: ReportOnOldCopies
    definition: ApiV2ReportDefinition
    new_copies: tuple[NewCopy, ...]


def _plan(
    databases: PolicyDatabases,
    stored: StoredOldPaths,
    copied_ids: Collection[int] | None,
) -> tuple[list[_ReportMove], SavedReportOutcome]:
    """Find the reports whose saved reports move, and the saved reports left.

    ``copied_ids`` is as for ``_new_copies``.
    """
    outcome = SavedReportOutcome()
    reports = [
        report
        for report in reports_on_old_copies(databases.v2_sessions, stored.old_copies)
        if report.saved_reports
        and (not report.runs.has_runs or report.runs.every_run_failed)
    ]
    new_copies = _new_copies(
        databases,
        stored,
        {
            old_policy_id
            for report in reports
            if not report.runs.has_runs and report.definition is not None
            for old_policy_id in report.old_policy_ids
        },
        copied_ids,
    )
    to_move = []
    for report in reports:
        if report.runs.has_runs:
            outcome.leave(report, EVERY_RUN_FAILED)
            continue
        if report.definition is None:
            outcome.leave(report, DEFINITION_NOT_REBUILT, report.not_rebuilt)
            continue
        found = [new_copies[old_policy_id] for old_policy_id in report.old_policy_ids]
        replacements = tuple(copy for copy in found if isinstance(copy, NewCopy))
        several = [ids for ids in found if isinstance(ids, list) and ids]
        if len(replacements) == len(found):
            to_move.append(_ReportMove(report, report.definition, replacements))
        elif several:
            outcome.leave(report, SEVERAL_NEW_COPIES, several[0])
        else:
            outcome.leave(report, NO_NEW_COPY)
    return to_move, outcome


def _replaced_side(side: PolicySide, policy_ids: Mapping[UUID, UUID]) -> PolicySide:
    if side.policy_id is None or side.policy_id not in policy_ids:
        return side
    return replace(side, policy_id=policy_ids[side.policy_id])


def _with_new_copies(
    definition: ApiV2ReportDefinition, new_copies: Collection[NewCopy]
) -> ApiV2ReportDefinition:
    """Return the definition with each old copy replaced by its new copy."""
    policy_ids = {
        copy.old_policy_id: copy.policy_id
        for copy in new_copies
        if copy.policy_id is not None
    }
    return replace(
        definition,
        baseline=_replaced_side(definition.baseline, policy_ids),
        reform=(
            None
            if definition.reform is None
            else _replaced_side(definition.reform, policy_ids)
        ),
    )


def _move(
    changes: RowChanges, saved: SavedReport, old_report_id: UUID, report_id: UUID
) -> bool:
    """Give the saved report the new report, if it still names the old one.

    Leave it when the old report or the saved report has a run since the run
    read them, or the saved report names another report. Return whether it
    moved.
    """
    session: Any = changes.session
    association = session.scalars(
        select(UserReportAssociation)
        .where(
            col(UserReportAssociation.id) == saved.id,
            col(UserReportAssociation.report_id) == old_report_id,
        )
        .with_for_update()
    ).one_or_none()
    if (
        association is None
        or association.current_report_run_id is not None
        or association.current_budget_window_run_id is not None
        or run_counts(session, [old_report_id])
    ):
        return False
    return changes.change(association, report_id=report_id)


def _error_detail(error: Exception) -> dict[str, str]:
    detail = {"error": type(error).__name__, "message": str(error)}
    if isinstance(error, ReportSubmissionRefusedError):
        detail["code"] = error.code
    return detail


def _move_report(
    databases: PolicyDatabases,
    backup: BackupFile,
    submitter: SimulationServiceReportSubmitter,
    move: _ReportMove,
    outcome: SavedReportOutcome,
) -> None:
    """Give the report's saved reports the report with its new copies."""
    report = move.report
    definition = _with_new_copies(move.definition, move.new_copies)
    if definition == move.definition:
        outcome.leave(report, DEFINITION_NOT_REBUILT, NO_SIDE_USES_IT)
        return
    try:
        report_id = submitter.find_or_create_report(definition)
    except (ReportSubmissionRefusedError, ReportSubmissionUnavailableError) as error:
        outcome.leave(report, FAILED, _error_detail(error))
        return
    for saved in report.saved_reports:
        try:
            with backed_up_transaction(databases.v2, backup) as changes:
                moved = _move(changes, saved, report.id, report_id)
        except SQLAlchemyError as error:
            outcome.left.append(
                LeftSavedReport(
                    saved, report.old_policy_ids, FAILED, _error_detail(error)
                )
            )
            continue
        if moved:
            outcome.moved.append(SavedReportMove(saved, move.new_copies, report_id))
        else:
            outcome.left.append(
                LeftSavedReport(saved, report.old_policy_ids, CHANGED_SINCE)
            )


@contextlib.contextmanager
def report_submitter_for(
    planned: SavedReportOutcome,
    build: Callable[
        [], SimulationServiceReportSubmitter
    ] = report_submitter_from_environment,
) -> Iterator[Callable[[], SimulationServiceReportSubmitter]]:
    """Yield a function that gives the simulation service's client, built once.

    When ``planned`` moves a saved report, the client is built at once, so
    settings it lacks stop a run before it writes anything; otherwise only
    when a saved report is to move after all. The client is closed after.
    """
    built = [build()] if planned.moved else []

    def submitter() -> SimulationServiceReportSubmitter:
        if not built:
            built.append(build())
        return built[0]

    try:
        yield submitter
    finally:
        for client in built:
            client.close()


def move_saved_reports_without_runs(
    databases: PolicyDatabases,
    backup: BackupFile,
    stored: StoredOldPaths,
    report_submitter: Callable[[], SimulationServiceReportSubmitter],
) -> SavedReportOutcome:
    """Give each saved report without runs on an old copy a report on the new one.

    Run it after the new copies are made. Each report is found or created
    once, however many saved reports name the old one, and each saved report
    moves in a transaction of its own. ``report_submitter`` gives the
    simulation service's client, called only when a saved report is to move;
    settings it lacks then leave each saved report ``failed``.
    """
    to_move, outcome = _plan(databases, stored, None)
    if not to_move:
        return outcome
    try:
        submitter = report_submitter()
    except (MissingSettingError, SimulationServiceUnavailableError) as error:
        for move in to_move:
            outcome.leave(move.report, FAILED, _error_detail(error))
        return outcome
    for move in to_move:
        _move_report(databases, backup, submitter, move, outcome)
    return outcome


def planned_saved_report_moves(
    databases: PolicyDatabases, stored: StoredOldPaths, copied_ids: Collection[int]
) -> SavedReportOutcome:
    """Say which saved reports a run would move, writing nothing and sending nothing."""
    to_move, outcome = _plan(databases, stored, copied_ids)
    outcome.moved.extend(
        SavedReportMove(saved, move.new_copies)
        for move in to_move
        for saved in move.report.saved_reports
    )
    return outcome
