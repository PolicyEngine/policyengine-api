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

An old copy's new copy is a UK policy whose values, under their current
names, are the old copy's, such as the copy that this run, or an earlier one,
made or found for an API v1 policy with those values, the old copy's own or
another. One on the running .py version's catalog comes first, then, in a dry
run, which stores no copy, the API v1 policies whose new copy would replace
it, and then one on the newest other catalog version: an earlier run's,
before API v1 moved to this .py version. The simulation service reads a
policy's values by their names, so a moved report calculates what the old one
would have, and a run moves what an earlier one couldn't.

A saved report whose report uses an old copy is left, and listed with one of
these reasons, when its report:

- ``every_run_failed``: has runs, which all failed. It keeps its report;
- ``definition_not_rebuilt``: can't be sent again as an
  ``ApiV2ReportDefinition`` (``scripts/saved_reports_on_old_copies.py``), or
  names the old copy only as its own policy, which neither simulation uses
  (``no_side_uses_the_old_copy``);
- ``no_new_copy``: uses an old copy whose values no policy has under current
  names, which no run replaces; this comes before every other reason but the
  first. ``several_new_copies``: more than one has them;
- ``failed``: the simulation service didn't give a report, or the saved
  report couldn't be written;
- ``changed_since``: was calculated, or the saved report changed or was
  deleted, after the run read it.

A saved report whose report has a run that didn't fail keeps it, unlisted.
So do a moved saved report's household links (``user_report_user_households``):
each names a household report that has a run.

The simulation service is reached as API v1's simulation client reaches it:
``SIM_ENTRYPOINT``, ``SIMULATION_ENTRYPOINT_URL`` and the ``GATEWAY_AUTH_*``
credentials.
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
    TaxBenefitModelVersion,
    UserReportAssociation,
)
from policyengine_api.dynamic_parameters import (
    canonical_parameter_name,
    is_dynamic_parameter,
)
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
    read_v1_policies,
    values_of_v1_policy,
)
from scripts.stored_row_rewrites import backed_up_transaction

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Mapping
    from datetime import datetime
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.libs.simulation_reports_without_runs import (
        SimulationServiceReportSubmitter,
    )
    from policyengine_api.services.v2.saved_record_migration.types import (
        ApiV2ReportDefinition,
        PolicySide,
    )
    from scripts.stored_policy_paths import (
        PolicyDatabases,
        PolicyValues,
        StoredOldPaths,
    )
    from scripts.stored_row_rewrites import BackupFile, RowChanges

    # What a left saved report's ``detail`` holds: which part of the
    # definition can't be sent, the policies with the old copy's values, or
    # the error.
    LeftDetail = str | list[UUID] | dict[str, str] | None

EVERY_RUN_FAILED = "every_run_failed"
DEFINITION_NOT_REBUILT = "definition_not_rebuilt"
NO_NEW_COPY = "no_new_copy"
SEVERAL_NEW_COPIES = "several_new_copies"
FAILED = "failed"
CHANGED_SINCE = "changed_since"
# Why a definition with its old copies replaced would be the report's own.
NO_SIDE_USES_IT = "no_side_uses_the_old_copy"
# The reasons that don't fail the closing check: no policy replaces the old
# copy, so nothing a later run could do would move the saved report.
KEPT_ON_THE_OLD_COPY = frozenset({NO_NEW_COPY})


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
    detail: LeftDetail = None


@dataclass
class SavedReportOutcome:
    """What a run did with saved reports, or what a dry run says one would."""

    moved: list[SavedReportMove] = field(default_factory=list)
    left: list[LeftSavedReport] = field(default_factory=list)

    def leave(
        self, report: ReportOnOldCopies, reason: str, detail: LeftDetail = None
    ) -> None:
        """Leave each of the report's saved reports, for one reason."""
        self.left.extend(
            LeftSavedReport(saved, report.old_policy_ids, reason, detail)
            for saved in report.saved_reports
        )


def running_catalog_version_id(databases: PolicyDatabases) -> UUID:
    """Return the ID of the UK catalog version of the running .py version."""
    with databases.v2_sessions() as session:
        return read_policy_catalog(
            session,
            UK,
            running_policyengine_version=databases.running_policyengine_version,
        ).model_version.id


@dataclass(frozen=True)
class _Candidate:
    """A policy with an old copy's values, and the catalog version it is on."""

    policy_id: UUID
    version_id: UUID
    version_created_at: datetime


def _policies_with_values(
    session: Session, model_id: UUID, old_policy_id: UUID
) -> list[_Candidate]:
    """Return the model's policies with the old copy's values, renamed.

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
    rows = session.execute(
        select(
            col(Policy.id),
            col(TaxBenefitModelVersion.id),
            col(TaxBenefitModelVersion.created_at),
        )
        .join(ParameterValue, col(ParameterValue.policy_id) == col(Policy.id))
        .join(Parameter, col(Parameter.id) == col(ParameterValue.parameter_id))
        .join(
            TaxBenefitModelVersion,
            col(TaxBenefitModelVersion.id) == col(Policy.tax_benefit_model_version_id),
        )
        .where(
            col(Policy.tax_benefit_model_id) == model_id,
            col(Policy.id) != old_policy_id,
            col(Parameter.name) == name,
            col(ParameterValue.start_date) == start,
        )
        .distinct()
    ).tuples()
    candidates = {row[0]: _Candidate(*row) for row in rows}
    values = copies_values(
        session,
        [CopyMapping(policy_id, None, "") for policy_id in candidates],
        str,
    )
    return sorted(
        (
            candidates[policy_id]
            for policy_id, policy_values in values.items()
            if policy_values == old_values
        ),
        key=lambda candidate: str(candidate.policy_id),
    )


def _on_newest_version(candidates: Collection[_Candidate]) -> list[UUID]:
    """Return the candidates on the most recently stored catalog version."""
    if not candidates:
        return []
    newest = max(
        candidates,
        key=lambda candidate: (candidate.version_created_at, str(candidate.version_id)),
    ).version_id
    return [
        candidate.policy_id
        for candidate in candidates
        if candidate.version_id == newest
    ]


def _chosen(old_policy_id: UUID, policy_ids: list[UUID]) -> NewCopy | list[UUID]:
    """Return the one new copy, or every policy when there are none or several."""
    if len(policy_ids) == 1:
        return NewCopy(old_policy_id, policy_ids[0])
    return policy_ids


def _planned_copies(
    databases: PolicyDatabases,
    old_policy_ids: Collection[UUID],
    copied_ids: Collection[int],
) -> dict[UUID, tuple[int, ...]]:
    """Return, for each old copy, the API v1 policies whose new copy has its values.

    A run gives each API v1 policy in ``copied_ids`` a new copy whose policy
    has its values under current names, one copy for equal values, and takes
    any policy with an old copy's values: so each counts, not only the old
    copy's own. The values of a dynamic don't count, as a moved report's sides
    keep theirs.
    """
    if not old_policy_ids:
        return {}
    policies_with: dict[PolicyValues, list[int]] = {}
    policies = read_v1_policies(databases.v1_sessions, UK, copied_ids)
    for policy_id in sorted(policies):
        values = values_of_v1_policy(UK, policies[policy_id].policy_json)
        if values is not None:
            policy_values = frozenset(
                value for value in values if not is_dynamic_parameter(UK, value[0])
            )
            policies_with.setdefault(policy_values, []).append(policy_id)
    with databases.v2_sessions() as session:
        old_values = copies_values(
            session,
            [CopyMapping(old_policy_id, None, "") for old_policy_id in old_policy_ids],
            lambda name: canonical_parameter_name(UK, name),
        )
    return {
        old_policy_id: tuple(policies_with[old_values[old_policy_id]])
        for old_policy_id in old_policy_ids
        if old_values[old_policy_id] in policies_with
    }


def _new_copies(
    databases: PolicyDatabases,
    old_policy_ids: Collection[UUID],
    copied_ids: Collection[int] | None,
    running_version_id: UUID,
) -> dict[UUID, NewCopy | list[UUID]]:
    """Return each old copy's new copy, or the list of policies with its values.

    ``copied_ids`` holds, in a dry run, the API v1 policies that a run would
    give a new copy; a run has made its copies already, and passes None.
    """
    with databases.v2_sessions() as session:
        model_id = session.get_one(TaxBenefitModelVersion, running_version_id).model_id
        found = {
            old_policy_id: _policies_with_values(session, model_id, old_policy_id)
            for old_policy_id in old_policy_ids
        }
    on_running = {
        old_policy_id: [
            candidate.policy_id
            for candidate in candidates
            if candidate.version_id == running_version_id
        ]
        for old_policy_id, candidates in found.items()
    }
    planned = (
        {}
        if copied_ids is None
        else _planned_copies(
            databases,
            [old_id for old_id, policy_ids in on_running.items() if not policy_ids],
            copied_ids,
        )
    )
    new_copies: dict[UUID, NewCopy | list[UUID]] = {}
    for old_policy_id, candidates in found.items():
        if on_running[old_policy_id]:
            new_copies[old_policy_id] = _chosen(
                old_policy_id, on_running[old_policy_id]
            )
        elif old_policy_id in planned:
            new_copies[old_policy_id] = NewCopy(
                old_policy_id, None, planned[old_policy_id]
            )
        else:
            new_copies[old_policy_id] = _chosen(
                old_policy_id, _on_newest_version(candidates)
            )
    return new_copies


@dataclass(frozen=True)
class _ReportMove:
    """A report whose saved reports move, with its old copies' new copies."""

    report: ReportOnOldCopies
    definition: ApiV2ReportDefinition
    new_copies: tuple[NewCopy, ...]


def _old_copies_in_sides(
    report: ReportOnOldCopies, definition: ApiV2ReportDefinition
) -> tuple[UUID, ...]:
    """Return the old copies that the definition's sides use."""
    sides = [
        definition.baseline,
        *([] if definition.reform is None else [definition.reform]),
    ]
    used = {side.policy_id for side in sides}
    return tuple(policy_id for policy_id in report.old_policy_ids if policy_id in used)


def _plan(
    databases: PolicyDatabases,
    stored: StoredOldPaths,
    copied_ids: Collection[int] | None,
) -> tuple[list[_ReportMove], SavedReportOutcome]:
    """Find the reports whose saved reports move, and the saved reports left.

    ``copied_ids`` is as for ``_new_copies``.
    """
    outcome = SavedReportOutcome()
    running_version_id = running_catalog_version_id(databases)
    reports = [
        report
        for report in reports_on_old_copies(
            databases.v2_sessions, stored.old_copies, running_version_id
        )
        if report.saved_reports
        and (not report.runs.has_runs or report.runs.every_run_failed)
    ]
    # Each report without runs, the old copies its sides use, and those whose
    # new copies are looked up: those, or every old copy it names.
    looked_up: list[tuple[ReportOnOldCopies, tuple[UUID, ...], tuple[UUID, ...]]] = []
    for report in reports:
        if report.runs.has_runs:
            outcome.leave(report, EVERY_RUN_FAILED)
            continue
        used = (
            ()
            if report.definition is None
            else _old_copies_in_sides(report, report.definition)
        )
        looked_up.append((report, used, used or report.old_policy_ids))
    new_copies = _new_copies(
        databases,
        {old_policy_id for _, _, ids in looked_up for old_policy_id in ids},
        copied_ids,
        running_version_id,
    )
    to_move = []
    for report, used, ids in looked_up:
        found = [new_copies[old_policy_id] for old_policy_id in ids]
        several = [
            policy_ids
            for policy_ids in found
            if isinstance(policy_ids, list) and policy_ids
        ]
        # No run replaces an old copy without a new copy, so that comes first.
        if any(copy == [] for copy in found):
            outcome.leave(report, NO_NEW_COPY)
        elif report.definition is None:
            outcome.leave(report, DEFINITION_NOT_REBUILT, report.not_rebuilt)
        elif not used:
            outcome.leave(report, DEFINITION_NOT_REBUILT, NO_SIDE_USES_IT)
        elif several:
            outcome.leave(report, SEVERAL_NEW_COPIES, several[0])
        else:
            replacements = tuple(copy for copy in found if isinstance(copy, NewCopy))
            to_move.append(_ReportMove(report, report.definition, replacements))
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
    """Name the error, and give its message and code when the command wrote them.

    A database error's message holds its statement, its values and the
    database's own text, so only its class is named.
    """
    detail = {"error": type(error).__name__}
    if isinstance(error, SQLAlchemyError):
        return detail
    detail["message"] = str(error)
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
