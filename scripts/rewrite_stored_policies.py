#!/usr/bin/env python3
"""Rewrite the policies that API v1 and API v2 have stored.

Usage::

    rewrite_stored_policies.py paths --dry-run
    rewrite_stored_policies.py paths --apply [--backup-file FILE]
    rewrite_stored_policies.py paths --restore FILE

``paths`` gives every stored UK policy the current names of its parameters.
Every route that creates a policy already does so
(``policyengine_api.dynamic_parameters``), so this moves the older ones.

- API v1's policies are rewritten under their own IDs, 200 to a transaction:
  their content and its hash. The hash that ``legacy_policy_mappings`` holds
  for the policy's API v2 copy follows right after each transaction.
- API v2's policies are never edited. A copy that names an old path gets a
  new copy beside it, made from the rewritten API v1 policy on the running
  catalog, or the policy that already has that content.
  ``legacy_policy_mappings`` then names the new copy, and so do the saved
  policies (``user_policies``) that belong to that API v1 policy. Reports,
  simulations and household jobs keep the old copy.
- A saved report (``user_report_associations``) whose report has no run and
  uses an old copy gets the report on the new copy from the simulation
  service, which starts no run (``scripts/saved_report_moves.py``).

It leaves and lists an API v1 policy that gives one parameter different values
under its two names, an API v2 policy that names an old path and has no API v1
policy behind it, and a saved policy that names an old copy and doesn't belong
to that copy's API v1 policy.

``--dry-run`` writes nothing, and prints what a run would do. ``--apply``
first writes each change to a backup file, which is new, holds stored rows and
is readable by its owner only: by default
``stored-policy-paths-<UTC time>.jsonl`` in the current directory.
``--restore`` undoes a run from its file. It leaves the new API v2 copies, as
API v1's runtime role can't delete policies. Each can be run again.

It prints one JSON document. After ``--apply`` that holds a closing check, and
the exit code is 0 only when every check passes: no record changed its policy,
every mapping changed has its API v1 policy's hash and values, no row failed,
and no saved report without runs is left on an old copy that a policy with its
values replaces. ``--restore`` exits 0 when every changed row is put back.
docs/migration/stored-policy-rewrite.md has the steps to run it.

Run it from a checkout of the commit deployed in that environment, since new
copies are bound to the running .py version's catalog. It connects as the
deployed API v1 does:

- API v1's database as ``POLICYENGINE_DB_USER`` (``policyengine`` without it),
  through the Cloud SQL connector: ``POLICYENGINE_DB_PASSWORD`` and
  ``POLICYENGINE_DB_INSTANCE_CONNECTION_NAME``;
- API v2's as the runtime role: ``V2_RUNTIME_DATABASE_URL`` (or
  ``V2_RUNTIME_DATABASE_URL_SECRET_RESOURCE``), ``V2_SUPABASE_PROJECT_REF``
  and ``V2_SUPABASE_ENVIRONMENT``. A dry run's transactions there are read only;
- the simulation service, only when a saved report moves, as API v1's
  simulation client does: ``SIM_ENTRYPOINT``, ``SIMULATION_ENTRYPOINT_URL``
  and the ``GATEWAY_AUTH_*`` credentials.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import col

from policyengine_api.constants import POLICYENGINE_VERSION
from policyengine_api.data.v1_models import Policy as V1Policy
from policyengine_api.data.v2.models import (
    Dynamic,
    LegacyPolicyMapping,
    Policy,
    UserPolicy,
)
from policyengine_api.data.v2.settings import load_v2_runtime_database_settings
from policyengine_api.dynamic_parameters import (
    ConflictingParameterSpellingsError,
    with_current_parameter_names,
)
from policyengine_api.services.v2.dynamics.database_connectors.reads import (
    read_dynamic_parameter_values,
)
from policyengine_api.services.v2.dynamics.validators import (
    DynamicCreationIntegrityError,
)
from policyengine_api.services.v2.policies.database_connectors.reads import (
    read_legacy_policy_mapping,
    read_parameter_values,
)
from policyengine_api.services.v2.policies.types import LegacyPolicySnapshot
from policyengine_api.services.v2.policies.validators import (
    LegacyPolicyTranslationError,
    PolicyCatalogValidationError,
    PolicyCreationIntegrityError,
)
from policyengine_api.utils import hash_object
from scripts.saved_report_moves import (
    move_saved_reports_without_runs,
    planned_saved_report_moves,
    report_submitter_for,
)
from scripts.stored_policy_path_report import (
    NewCopy,
    PathOutcome,
    PlannedCopy,
    closing_check,
    left_reasons,
    listed,
    outcome_document,
    saved_reports_document,
)
from scripts.stored_policy_paths import (
    UK,
    HashPlan,
    PolicyDatabases,
    StoredOldPaths,
    dynamics_naming_an_old_path,
    hashes_under_current_names,
    mappings_with_another_hash,
    plan_hashes,
    policies_naming_a_payroll_cap,
    read_saved_policies,
    read_stored_old_paths,
    read_v1_hashes,
    read_v1_policies,
    records_by_policy,
    records_naming,
    saved_policies_left_behind,
    saved_policies_on_another_copy,
)
from scripts.stored_row_rewrites import (
    BackupFile,
    RowChanges,
    backed_up_transaction,
    restore,
    rewrite_in_batches,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Sequence
    from contextlib import AbstractContextManager
    from uuid import UUID

    from policyengine_api.services.v2.policies.types import LegacyPolicyCopy
    from policyengine_api.supported_countries import SupportedCountryId

CopyT = TypeVar("CopyT", bound=PlannedCopy)

PATHS_COMMAND = "rewrite_stored_policies.py paths"
# What a copy that can't be made raises, beside a database error.
COPY_ERRORS = (
    LegacyPolicyTranslationError,
    PolicyCatalogValidationError,
    PolicyCreationIntegrityError,
    DynamicCreationIntegrityError,
    ValidationError,
)


class CopyFailedError(Exception):
    """An API v1 policy can't get a new copy; ``reason`` is a fixed word."""

    def __init__(self, policy_id: int, reason: str) -> None:
        """Name the API v1 policy and why it has no new copy."""
        self.reason = reason
        super().__init__(f"API v1 policy {policy_id} has no new copy: {reason}")


@dataclass
class V1PathRewrites:
    """What ``rewrite_v1_paths`` did, by API v1 policy ID.

    ``old_hashes`` holds the hash each rewritten policy had, ``followed`` the
    policies whose mapping got the new one, and ``errors`` the class of the
    error that stopped each of the others.
    """

    old_hashes: dict[int, str] = field(default_factory=dict)
    followed: set[int] = field(default_factory=set)
    errors: dict[int, str] = field(default_factory=dict)


def _follow_new_hashes(
    databases: PolicyDatabases, backup: BackupFile, hashes: dict[int, tuple[str, str]]
) -> set[int]:
    """Give the policies' mappings their new hash, and return those that changed.

    ``hashes`` holds each policy's old and new hash by its ID. A mapping that
    doesn't hold the old one is left.
    """
    followed = set()
    with backed_up_transaction(databases.v2, backup) as changes:
        for mapping in changes.session.scalars(
            select(LegacyPolicyMapping)
            .where(
                col(LegacyPolicyMapping.country_id) == UK,
                col(LegacyPolicyMapping.legacy_policy_id).in_(hashes),
            )
            .order_by(col(LegacyPolicyMapping.legacy_policy_id))
            .with_for_update()
        ):
            old_hash, new_hash = hashes[mapping.legacy_policy_id]
            if mapping.source_policy_hash == old_hash:
                changes.change(mapping, source_policy_hash=new_hash)
                followed.add(mapping.legacy_policy_id)
    return followed


def rewrite_v1_paths(
    databases: PolicyDatabases, backup: BackupFile, policy_ids: Sequence[int]
) -> V1PathRewrites:
    """Give these UK policies current names and the hash of their new content.

    Each batch's hashes are written to ``legacy_policy_mappings`` right after
    its transaction, since two databases can't share one.
    """
    rewrites = V1PathRewrites()

    def rewrite_batch(batch: Sequence[int]) -> None:
        hashes: dict[int, tuple[str, str]] = {}
        with backed_up_transaction(databases.v1, backup) as changes:
            for policy in changes.session.scalars(
                select(V1Policy)
                .where(V1Policy.country_id == UK, V1Policy.id.in_(batch))
                .order_by(V1Policy.id)
                .with_for_update()
            ):
                policy_json = with_current_parameter_names(UK, policy.policy_json)
                if policy_json == policy.policy_json:
                    continue
                old_hash, new_hash = policy.policy_hash, hash_object(policy_json)
                changes.change(policy, policy_json=policy_json, policy_hash=new_hash)
                hashes[policy.id] = (old_hash, new_hash)
        rewrites.old_hashes.update(
            (policy_id, old_hash) for policy_id, (old_hash, _) in hashes.items()
        )
        # The policies are committed, so a failure here must not run the batch
        # again. The run writes the hashes that are still missing at its end.
        with contextlib.suppress(SQLAlchemyError):
            rewrites.followed |= _follow_new_hashes(databases, backup, hashes)

    for failed in rewrite_in_batches(
        policy_ids,
        rewrite_batch,
        errors=(SQLAlchemyError, ConflictingParameterSpellingsError),
    ):
        rewrites.errors[failed.item] = type(failed.error).__name__
    return rewrites


def _follow_missing_hashes(
    databases: PolicyDatabases, backup: BackupFile, expected_hashes: dict[int, str]
) -> tuple[set[int], dict[int, str]]:
    """Write the new hashes that a run, this one or an earlier one, didn't.

    ``expected_hashes`` holds the hash each mapping must still have. Return the
    policies whose mapping got its hash, and the class of the error that
    stopped each of the others.
    """
    current_hashes = read_v1_hashes(databases.v1_sessions, UK)
    missing = {
        policy_id: (expected_hash, current_hashes[policy_id])
        for policy_id, expected_hash in expected_hashes.items()
        if current_hashes.get(policy_id, expected_hash) != expected_hash
    }
    followed: set[int] = set()

    def follow_batch(batch: Sequence[int]) -> None:
        nonlocal followed
        followed |= _follow_new_hashes(
            databases, backup, {policy_id: missing[policy_id] for policy_id in batch}
        )

    failed = rewrite_in_batches(sorted(missing), follow_batch)
    return followed, {failure.item: type(failure.error).__name__ for failure in failed}


def _snapshot(
    databases: PolicyDatabases, country_id: SupportedCountryId, policy_id: int
) -> LegacyPolicySnapshot:
    """Read an API v1 policy as the copy to API v2 takes it."""
    policy = read_v1_policies(databases.v1_sessions, country_id, [policy_id]).get(
        policy_id
    )
    if policy is None:
        raise CopyFailedError(policy_id, "api_v1_policy_missing")
    return LegacyPolicySnapshot.model_validate(
        {
            "country_id": country_id,
            "legacy_policy_id": policy_id,
            "label": policy.label,
            "api_version": policy.api_version,
            "policy_json": policy.policy_json,
            "source_policy_hash": policy.policy_hash,
        }
    )


@contextlib.contextmanager
def _copy_failures(policy_id: int) -> Iterator[None]:
    """Raise CopyFailedError for what stops one policy's copy."""
    try:
        yield
    except LegacyPolicyTranslationError as error:
        raise CopyFailedError(policy_id, error.reason.value) from error
    except (*COPY_ERRORS, SQLAlchemyError) as error:
        raise CopyFailedError(policy_id, type(error).__name__) from error


def _note_added(changes: RowChanges, copied: LegacyPolicyCopy) -> None:
    """Name the policy and dynamic this transaction stored, with their values."""
    session: Any = changes.session
    if copied.policy_created:
        changes.added(
            session.get_one(Policy, copied.policy_id),
            *read_parameter_values(session, copied.policy_id),
        )
    if copied.dynamic_created and copied.dynamic_id is not None:
        changes.added(
            session.get_one(Dynamic, copied.dynamic_id),
            *read_dynamic_parameter_values(session, copied.dynamic_id),
        )


def _move_saved_policies(
    changes: RowChanges,
    user_policy_ids: Collection[UUID],
    old_policy_id: UUID,
    new_policy_id: UUID,
) -> list[UUID]:
    """Move those of these saved policies that still name the old copy.

    Return their IDs.
    """
    moved_ids = []
    for saved_policy in changes.session.scalars(
        select(UserPolicy)
        .where(
            col(UserPolicy.id).in_(user_policy_ids),
            col(UserPolicy.policy_id) == old_policy_id,
        )
        .order_by(col(UserPolicy.id))
        .with_for_update()
    ):
        changes.change(saved_policy, policy_id=new_policy_id)
        moved_ids.append(saved_policy.id)
    return moved_ids


def copy_again(
    databases: PolicyDatabases,
    backup: BackupFile,
    country_id: SupportedCountryId,
    policy_id: int,
) -> NewCopy:
    """Copy an API v1 policy into API v2 again, as it is now, in one transaction.

    The copy is made by the function that makes a policy's first one, on the
    running catalog, and is the API v2 policy that already has the content
    when there is one. ``legacy_policy_mappings`` then names it, and so do the
    saved policies that named the old copy and belong to the API v1 policy.
    The old copy stays. Raise CopyFailedError when the copy can't be made.
    """
    from policyengine_api.services.v2.policies.services import (
        store_translated_legacy_policy,
        translated_legacy_policy,
    )

    with (
        _copy_failures(policy_id),
        backed_up_transaction(databases.v2, backup) as changes,
    ):
        session: Any = changes.session
        snapshot = _snapshot(databases, country_id, policy_id)
        mapping = read_legacy_policy_mapping(
            session, country_id=country_id, legacy_policy_id=policy_id, lock=True
        )
        if mapping is None:
            raise CopyFailedError(policy_id, "never_copied")
        old_policy_id = mapping.policy_id
        copied = store_translated_legacy_policy(
            session,
            translated_legacy_policy(
                session,
                snapshot,
                running_policyengine_version=databases.running_policyengine_version,
            ),
        )
        _note_added(changes, copied)
        changes.change(
            mapping,
            policy_id=copied.policy_id,
            dynamic_id=copied.dynamic_id,
            source_policy_hash=snapshot.source_policy_hash,
        )
        moved_ids = _move_saved_policies(
            changes,
            [
                saved.id
                for saved in read_saved_policies(databases, country_id, [old_policy_id])
                if policy_id in saved.api_v1_policy_ids
            ],
            old_policy_id,
            copied.policy_id,
        )
    return NewCopy(
        api_v1_policy_id=policy_id,
        old_policy_id=old_policy_id,
        user_policy_ids=moved_ids,
        policy_id=copied.policy_id,
        policy_created=copied.policy_created,
    )


def _move_saved_policies_left_behind(
    databases: PolicyDatabases, backup: BackupFile, old_policy_ids: Collection[UUID]
) -> tuple[list[UUID], dict[UUID, str]]:
    """Move the saved policies that ``copy_again`` was too early to see.

    A save that read ``legacy_policy_mappings`` before a copy's transaction
    committed can store the old copy after it, in this run or in an earlier
    one that stopped. Return the saved policies that moved, and the class of
    the error that stopped each of the others.
    """
    moved_ids: list[UUID] = []
    errors: dict[UUID, str] = {}
    for move in saved_policies_left_behind(
        databases,
        old_policy_ids,
        read_saved_policies(databases, UK, old_policy_ids),
    ):
        try:
            with backed_up_transaction(databases.v2, backup) as changes:
                just_moved = _move_saved_policies(
                    changes,
                    [move.user_policy_id],
                    move.old_policy_id,
                    move.new_policy_id,
                )
        except SQLAlchemyError as error:
            errors[move.user_policy_id] = type(error).__name__
        else:
            moved_ids += just_moved
    return moved_ids, errors


def _plan_copy(
    databases: PolicyDatabases, stored: StoredOldPaths, old_id: UUID, policy_id: int
) -> PlannedCopy:
    """Check that the policy's new copy can be made, and list what would move."""
    from policyengine_api.services.v2.policies.services import (
        translated_legacy_policy,
    )

    with _copy_failures(policy_id), databases.v2_sessions() as session:
        translated_legacy_policy(
            session,
            _snapshot(databases, UK, policy_id),
            running_policyengine_version=databases.running_policyengine_version,
        )
    return PlannedCopy(
        api_v1_policy_id=policy_id,
        old_policy_id=old_id,
        user_policy_ids=[
            saved.id
            for saved in stored.saved_policies
            if saved.policy_id == old_id and policy_id in saved.api_v1_policy_ids
        ],
    )


def _copies(
    stored: StoredOldPaths,
    left_ids: Collection[int],
    make_copy: Callable[[UUID, int], CopyT],
) -> tuple[list[CopyT], dict[int, str]]:
    """Make a new copy for each API v1 policy of each old copy, but those left.

    Return them, and why each of the others has none.
    """
    new_copies: list[CopyT] = []
    errors: dict[int, str] = {}
    for old_policy_id, policy_ids in stored.old_copies.items():
        for policy_id in policy_ids:
            if policy_id in left_ids:
                continue
            try:
                new_copies.append(make_copy(old_policy_id, policy_id))
            except CopyFailedError as error:
                errors[policy_id] = error.reason
    return new_copies, errors


def _plan(
    databases: PolicyDatabases, stored: StoredOldPaths, hash_plan: HashPlan
) -> PathOutcome:
    """Work out what a run would do, writing nothing."""
    new_copies, copy_errors = _copies(
        stored,
        stored.conflicts,
        lambda old_id, policy_id: _plan_copy(databases, stored, old_id, policy_id),
    )
    rewritten = [
        policy_id
        for policy_id in stored.api_v1_policy_ids
        if policy_id not in stored.conflicts
    ]
    new_hashes = hashes_under_current_names(
        databases, hash_plan.to_follow.keys() & set(rewritten)
    )
    return PathOutcome(
        rewritten=rewritten,
        # After an undo, a mapping can have the new hash already.
        followed=sorted(
            policy_id
            for policy_id, mapped_hash in hash_plan.to_follow.items()
            if mapped_hash != new_hashes.get(policy_id)
        ),
        new_copies=new_copies,
        errors={},
        mapping_errors={},
        copy_errors=copy_errors,
        moved_later=[
            move.user_policy_id
            for move in saved_policies_left_behind(
                databases,
                stored.old_copies,
                stored.saved_policies,
                copied_ids={copy.api_v1_policy_id for copy in new_copies},
            )
        ],
        move_errors={},
    )


def _apply(
    databases: PolicyDatabases,
    stored: StoredOldPaths,
    hash_plan: HashPlan,
    backup: BackupFile,
) -> PathOutcome:
    """Rewrite API v1's policies, and then give API v2 its new copies."""
    rewrites = rewrite_v1_paths(
        databases,
        backup,
        [
            policy_id
            for policy_id in stored.api_v1_policy_ids
            if policy_id not in stored.conflicts
        ],
    )
    # The plan has the hash that a mapping really holds, and this run's old
    # hashes only add the mappings made since the plan.
    followed_later, mapping_errors = _follow_missing_hashes(
        databases, backup, {**rewrites.old_hashes, **hash_plan.to_follow}
    )
    new_copies, copy_errors = _copies(
        stored,
        stored.conflicts.keys() | rewrites.errors.keys(),
        lambda _old_id, policy_id: copy_again(databases, backup, UK, policy_id),
    )
    moved_later, move_errors = _move_saved_policies_left_behind(
        databases, backup, stored.old_copies
    )
    return PathOutcome(
        rewritten=sorted(rewrites.old_hashes),
        followed=sorted(rewrites.followed | followed_later),
        new_copies=new_copies,
        errors=rewrites.errors,
        mapping_errors=mapping_errors,
        copy_errors=copy_errors,
        moved_later=moved_later,
        move_errors=move_errors,
    )


def rewrite_paths(
    databases: PolicyDatabases, backup: BackupFile | None
) -> dict[str, Any]:
    """Run ``paths``, or without a backup file only plan it; return the document."""
    stored = read_stored_old_paths(databases)
    hash_plan = plan_hashes(databases, stored)
    document: dict[str, Any] = {
        "command": "paths",
        "mode": "dry_run" if backup is None else "apply",
        "environment": databases.environment,
        "api_v1_instance": databases.api_v1_instance,
        "policyengine_version": databases.running_policyengine_version,
    }
    found = {
        "named_by": records_naming(databases.v2_sessions, stored.old_copies),
        "dynamics_naming_an_old_path": listed(
            dynamics_naming_an_old_path(databases.v2_sessions)
        ),
        "naming_a_payroll_cap": {
            name: listed(ids)
            for name, ids in policies_naming_a_payroll_cap(databases).items()
        },
    }
    # A run plans first too: a catalog that isn't published, or settings the
    # simulation service needs for a saved report to move, stop it here,
    # before it writes anything.
    outcome = _plan(databases, stored, hash_plan)
    planned = planned_saved_report_moves(
        databases, stored, {copy.api_v1_policy_id for copy in outcome.new_copies}
    )
    if backup is None:
        reasons = left_reasons(stored, outcome)
        return (
            document
            | outcome_document(stored, hash_plan, outcome, reasons)
            | saved_reports_document(planned)
            | found
        )
    records_before = records_by_policy(databases)
    with report_submitter_for(planned) as report_submitter:
        outcome = _apply(databases, stored, hash_plan, backup)
        saved_reports = move_saved_reports_without_runs(
            databases, backup, stored, report_submitter
        )
    reasons = left_reasons(stored, outcome)
    return (
        document
        | {"backup_file": str(backup.path)}
        | outcome_document(stored, hash_plan, outcome, reasons)
        | saved_reports_document(saved_reports)
        | found
        | {
            "closing_check": closing_check(
                databases, records_before, stored, hash_plan, outcome, saved_reports
            )
        }
    )


def restore_paths(
    databases: PolicyDatabases, path: Path
) -> tuple[dict[str, Any], bool]:
    """Undo a run from its backup file.

    Return the document, and whether every changed row has its old values back.
    """
    restored = restore(
        path,
        [databases.v1, databases.v2],
        command=PATHS_COMMAND,
        environment=databases.names,
    )
    document = {
        "command": "paths",
        "mode": "restore",
        "environment": databases.environment,
        "api_v1_instance": databases.api_v1_instance,
        "backup_file": str(path),
        "put_back": restored.put_back,
        "already_put_back": restored.already_put_back,
        "deleted": restored.deleted,
        "already_deleted": restored.already_deleted,
        "left": [
            {
                "database": row.database,
                "table": row.table_name,
                "key": row.key,
                "change": row.change,
                "reason": row.reason.value,
            }
            | ({} if row.detail is None else {"detail": row.detail})
            for row in restored.left
        ],
        "mappings_with_another_hash": listed(mappings_with_another_hash(databases)),
        "saved_policies_on_another_copy": listed(
            saved_policies_on_another_copy(databases)
        ),
    }
    return document, restored.every_changed_row_is_back


@contextlib.contextmanager
def databases_from_environment(*, read_only: bool) -> Iterator[PolicyDatabases]:
    """Open both databases as the deployed API v1 does."""
    from policyengine_api.data.orm import (  # noqa: PLC0415  # importing it builds API v1's logging on the present standard output, which main redirects
        close_v1_engines,
        get_remote_database_config,
        get_v1_session_factory,
    )
    from policyengine_api.data.v2.database import (
        unpooled_v2_read_only_sessions,
        unpooled_v2_sessions,
    )

    open_v2_sessions = (
        unpooled_v2_read_only_sessions if read_only else unpooled_v2_sessions
    )
    v2_settings = load_v2_runtime_database_settings()
    try:
        with open_v2_sessions(v2_settings.connection.url) as v2_sessions:
            yield PolicyDatabases(
                v1_sessions=get_v1_session_factory(),
                v2_sessions=v2_sessions,
                running_policyengine_version=POLICYENGINE_VERSION,
                environment=v2_settings.target.environment,
                api_v1_instance=get_remote_database_config()[
                    "instance_connection_name"
                ],
            )
    finally:
        close_v1_engines()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Rewrite the policies that API v1 and API v2 have stored."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    paths = commands.add_parser(
        "paths", help="Give stored UK policies their parameters' current names"
    )
    mode = paths.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--dry-run", action="store_true", help="Print what a run would do"
    )
    mode.add_argument("--apply", action="store_true", help="Rewrite the policies")
    mode.add_argument(
        "--restore",
        type=Path,
        metavar="FILE",
        help="Undo a run from the backup file it wrote",
    )
    paths.add_argument(
        "--backup-file",
        type=Path,
        metavar="FILE",
        help=(
            "Where --apply writes its backup file, which must not exist yet "
            "(stored-policy-paths-<UTC time>.jsonl without it)"
        ),
    )
    return parser


def _run(
    databases: PolicyDatabases, arguments: argparse.Namespace
) -> tuple[dict[str, Any], bool]:
    """Run the mode asked for; return its document, and whether it succeeded."""
    if arguments.restore is not None:
        return restore_paths(databases, arguments.restore)
    if arguments.dry_run:
        return rewrite_paths(databases, None), True
    path = arguments.backup_file or Path(
        f"stored-policy-paths-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.jsonl"
    )
    with BackupFile(path, command=PATHS_COMMAND, environment=databases.names) as backup:
        # Said first, for a run that stops before it can print its document.
        print(f"Writing the backup file {path.absolute()}", file=sys.stderr)
        document = rewrite_paths(databases, backup)
    return document, document["closing_check"]["passed"]


def main(
    argv: Sequence[str] | None = None,
    *,
    databases_factory: Callable[..., AbstractContextManager[PolicyDatabases]] = (
        databases_from_environment
    ),
) -> int:
    """Run the command and print its document; return 0 when its check passes.

    Bad arguments exit 2 before anything connects. A failure that stops the
    whole run, such as missing settings or an unreachable database, raises, so
    Python prints its traceback and exits with 1.
    """
    parser = _parser()
    arguments = parser.parse_args(argv)
    if arguments.backup_file is not None and not arguments.apply:
        parser.error("--backup-file goes with --apply only")
    if arguments.restore is not None and not arguments.restore.is_file():
        parser.error(f"{arguments.restore} is not a file")
    # API v1's logs go to standard output, which holds the document alone.
    with (
        contextlib.redirect_stdout(sys.stderr),
        databases_factory(read_only=arguments.dry_run) as databases,
    ):
        document, succeeded = _run(databases, arguments)
    print(json.dumps(document, indent=2, default=str))
    return 0 if succeeded else 1


if __name__ == "__main__":
    sys.exit(main())
