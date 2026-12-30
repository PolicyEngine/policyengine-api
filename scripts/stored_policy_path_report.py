"""What a run of ``rewrite_stored_policies.py paths`` did, and its closing check.

A run's outcome is described against what named an old path before it
(``StoredOldPaths``), so a dry run, whose outcome is planned, prints the same
lists. The closing check reads both databases again.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from scripts.saved_report_moves import (
    KEPT_ON_THE_OLD_COPY,
    running_catalog_version_id,
)
from scripts.saved_reports_on_old_copies import reports_on_old_copies
from scripts.stored_policy_paths import (
    UK,
    policies_with_their_copys_values,
    read_mappings,
    read_stored_old_paths,
    read_v1_hashes,
    records_by_policy,
    saved_policies_left_behind,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from uuid import UUID

    from scripts.saved_report_moves import (
        LeftSavedReport,
        SavedReportMove,
        SavedReportOutcome,
    )
    from scripts.saved_reports_on_old_copies import SavedReport
    from scripts.stored_policy_paths import (
        HashPlan,
        PolicyDatabases,
        SavedPolicy,
        StoredOldPaths,
    )


@dataclass(frozen=True)
class PlannedCopy:
    """An API v1 policy that gets a new copy, and the saved policies that move to it."""

    api_v1_policy_id: int
    old_policy_id: UUID
    user_policy_ids: list[UUID]


@dataclass(frozen=True)
class NewCopy(PlannedCopy):
    """The new copy a run gave an API v1 policy.

    ``policy_created`` says whether it stored the policy, rather than found it.
    """

    policy_id: UUID
    policy_created: bool


@dataclass(frozen=True)
class PathOutcome:
    """What a run did, or what a dry run says one would do.

    By API v1 policy ID, ``errors`` holds why one wasn't rewritten,
    ``mapping_errors`` why its mapping didn't get the new hash, and
    ``copy_errors`` why it got no new copy. ``moved_later`` holds the saved
    policies that moved to a copy made before, and ``move_errors`` why one
    didn't, by its ID.
    """

    rewritten: list[int]
    followed: list[int]
    new_copies: Sequence[PlannedCopy]
    errors: dict[int, str]
    mapping_errors: dict[int, str]
    copy_errors: dict[int, str]
    moved_later: list[UUID]
    move_errors: dict[UUID, str]

    @property
    def moved_ids(self) -> set[UUID]:
        """Every saved policy that moved to another copy."""
        return {
            *self.moved_later,
            *(
                saved_id
                for copy in self.new_copies
                for saved_id in copy.user_policy_ids
            ),
        }


@dataclass(frozen=True)
class LeftReasons:
    """Why each row that named an old path before the run still does, by its ID."""

    api_v1_policies: dict[int, str]
    api_v2_policies: dict[UUID, str]
    user_policies: dict[UUID, str]


def _reason_not_copied(policy_ids: Collection[int], outcome: PathOutcome) -> str:
    """Say why these API v1 policies have no new copy."""
    if any(policy_id in outcome.copy_errors for policy_id in policy_ids):
        return "copy_failed"
    return "api_v1_policy_left"


def _reason_not_moved(
    saved: SavedPolicy, policy_ids: Collection[int], outcome: PathOutcome
) -> str:
    """Say why a saved policy still names the old copy of these API v1 policies."""
    if saved.id in outcome.move_errors:
        return "failed"
    if not policy_ids:
        return "no_api_v1_policy"
    own_ids = saved.api_v1_policy_ids.intersection(policy_ids)
    if own_ids:
        return _reason_not_copied(own_ids, outcome)
    return "not_of_the_copys_api_v1_policy"


def left_reasons(stored: StoredOldPaths, outcome: PathOutcome) -> LeftReasons:
    """Say why each row that named an old path isn't moved by this outcome.

    An old copy whose every API v1 policy has a new one is
    ``replaced_by_a_new_copy``.
    """
    copied_ids = {copy.api_v1_policy_id for copy in outcome.new_copies}

    def copys_reason(policy_ids: list[int]) -> str:
        if not policy_ids:
            return "no_api_v1_policy"
        left_ids = [
            policy_id for policy_id in policy_ids if policy_id not in copied_ids
        ]
        if left_ids:
            return _reason_not_copied(left_ids, outcome)
        return "replaced_by_a_new_copy"

    moved_ids = outcome.moved_ids
    return LeftReasons(
        api_v1_policies={
            **dict.fromkeys(stored.conflicts, "conflicting_values"),
            **dict.fromkeys(outcome.errors, "failed"),
        },
        api_v2_policies={
            policy_id: copys_reason(policy_ids)
            for policy_id, policy_ids in stored.old_copies.items()
        },
        user_policies={
            saved.id: _reason_not_moved(
                saved, stored.old_copies[saved.policy_id], outcome
            )
            for saved in stored.saved_policies
            if saved.id not in moved_ids
        },
    )


def listed(ids: Collection[Any]) -> dict[str, Any]:
    """Return the IDs with their count, as the document prints them."""
    return {"count": len(ids), "ids": list(ids)}


def _left_v1_policies(
    stored: StoredOldPaths, outcome: PathOutcome, reasons: dict[int, str]
) -> list[dict[str, Any]]:
    return [
        {"id": policy_id, "reason": reason}
        | (
            {"parameter_names": stored.conflicts[policy_id]}
            if policy_id in stored.conflicts
            else {"error": outcome.errors[policy_id]}
        )
        for policy_id, reason in sorted(reasons.items())
    ]


def _left_v2_policies(
    stored: StoredOldPaths, outcome: PathOutcome, reasons: LeftReasons
) -> list[dict[str, Any]]:
    copied_ids = {copy.api_v1_policy_id for copy in outcome.new_copies}
    left = []
    for policy_id, reason in reasons.api_v2_policies.items():
        if reason == "replaced_by_a_new_copy":
            continue
        api_v1_policy_ids = [
            v1_id for v1_id in stored.old_copies[policy_id] if v1_id not in copied_ids
        ]
        errors = {
            v1_id: outcome.copy_errors[v1_id]
            for v1_id in api_v1_policy_ids
            if v1_id in outcome.copy_errors
        }
        described = {
            "id": policy_id,
            "reason": reason,
            "api_v1_policy_ids": api_v1_policy_ids,
            "user_policy_ids": [
                saved.id
                for saved in stored.saved_policies
                if saved.policy_id == policy_id and saved.id in reasons.user_policies
            ],
        }
        left.append(described | ({"errors": errors} if errors else {}))
    return left


def outcome_document(
    stored: StoredOldPaths,
    hash_plan: HashPlan,
    outcome: PathOutcome,
    reasons: LeftReasons,
) -> dict[str, Any]:
    """Describe what a run changed and left, or would."""
    return {
        "api_v1_policies": {
            "rewritten": listed(outcome.rewritten),
            "left": _left_v1_policies(stored, outcome, reasons.api_v1_policies),
        },
        "legacy_policy_mappings": {
            "new_hash": listed(outcome.followed),
            "with_another_hash": listed(hash_plan.with_another_hash),
            "copy_with_other_values": listed(hash_plan.with_other_values),
            "failed": [
                {"api_v1_policy_id": policy_id, "error": error}
                for policy_id, error in sorted(outcome.mapping_errors.items())
            ],
        },
        "api_v2_policies": {
            "new_copies": [asdict(copy) for copy in outcome.new_copies],
            "left": _left_v2_policies(stored, outcome, reasons),
        },
        "user_policies": {
            "moved": listed(sorted(outcome.moved_ids, key=str)),
            "left": [
                {
                    "id": saved.id,
                    "policy_id": saved.policy_id,
                    "reason": reasons.user_policies[saved.id],
                    "api_v1_policy_ids": stored.old_copies[saved.policy_id],
                    "own_api_v1_policy_ids": sorted(saved.api_v1_policy_ids),
                }
                | (
                    {"error": outcome.move_errors[saved.id]}
                    if saved.id in outcome.move_errors
                    else {}
                )
                for saved in stored.saved_policies
                if saved.id in reasons.user_policies
            ],
        },
    }


def _saved_report(saved: SavedReport) -> dict[str, Any]:
    """Name a saved report, its report, and its user or the server that created it."""
    owner = (
        {"user_id": saved.user_id}
        if saved.user_id is not None
        else {"created_by_client_id": saved.created_by_client_id}
    )
    return {"id": saved.id, "old_report_id": saved.report_id} | owner


def _moved_saved_report(move: SavedReportMove) -> dict[str, Any]:
    new_copies = [
        {"old_policy_id": copy.old_policy_id}
        | (
            {"policy_id": copy.policy_id}
            if copy.policy_id is not None
            else {"new_copy_of_api_v1_policy_ids": list(copy.api_v1_policy_ids)}
        )
        for copy in move.new_copies
    ]
    return (
        _saved_report(move.saved_report)
        | ({} if move.report_id is None else {"report_id": move.report_id})
        | {"new_copies": new_copies}
    )


def _left_saved_report(left: LeftSavedReport) -> dict[str, Any]:
    return (
        _saved_report(left.saved_report)
        | {"old_policy_ids": list(left.old_policy_ids), "reason": left.reason}
        | ({} if left.detail is None else {"detail": left.detail})
    )


def saved_reports_document(outcome: SavedReportOutcome) -> dict[str, Any]:
    """Describe the saved reports a run moved and left, or would."""
    return {
        "user_report_associations": {
            "moved": [_moved_saved_report(move) for move in outcome.moved],
            "left": [_left_saved_report(left) for left in outcome.left],
        }
    }


def _saved_reports_check(
    databases: PolicyDatabases,
    old_policy_ids: Collection[UUID],
    outcome: SavedReportOutcome,
) -> dict[str, int]:
    """Count the saved reports whose report has no run and uses an old copy.

    Each counts under the reason the run left it for, or ``unexpected`` when
    the run didn't see it.
    """
    reasons = {left.saved_report.id: left.reason for left in outcome.left}
    return dict(
        sorted(
            Counter(
                reasons.get(saved.id, "unexpected")
                for report in reports_on_old_copies(
                    databases.v2_sessions,
                    old_policy_ids,
                    running_catalog_version_id(databases),
                )
                if not report.runs.has_runs
                for saved in report.saved_reports
            ).items()
        )
    )


def _records_check(
    before: dict[str, dict[Any, Any]], after: dict[str, dict[Any, Any]]
) -> dict[str, dict[str, Any]]:
    """Compare how many records each policy has before and after the run.

    API v1 goes on storing and deleting records meanwhile, so the counts are
    of the records in both reads. A policy's count differs only if one of
    those changed its policy.
    """
    return {
        name: {
            "before": len(before[name]),
            "after": len(after[name]),
            "added_meanwhile": len(after[name].keys() - before[name].keys()),
            "removed_meanwhile": len(before[name].keys() - after[name].keys()),
            "changed_policy": [
                record_id
                for record_id, policy in before[name].items()
                if after[name].get(record_id, policy) != policy
            ],
        }
        for name in before
    }


def _mappings_check(
    databases: PolicyDatabases, policy_ids: Collection[int]
) -> dict[str, Any]:
    """Read these policies' mappings again, and compare each with its policy."""
    hashes = read_v1_hashes(databases.v1_sessions, UK)
    mappings = {
        policy_id: mapping
        for policy_id, mapping in read_mappings(databases.v2_sessions, UK).items()
        if policy_id in policy_ids
    }
    equal_ids = policies_with_their_copys_values(
        databases, UK, mappings, old_names_are_equal=False
    )
    return {
        "checked": len(mappings),
        "wrong": [
            {
                "api_v1_policy_id": policy_id,
                "problem": (
                    "hash"
                    if mapping.source_policy_hash != hashes.get(policy_id)
                    else "values"
                ),
            }
            for policy_id, mapping in mappings.items()
            if mapping.source_policy_hash != hashes.get(policy_id)
            or policy_id not in equal_ids
        ],
    }


def _saved_reasons_now(
    databases: PolicyDatabases,
    stored: StoredOldPaths,
    now: StoredOldPaths,
    outcome: PathOutcome,
) -> dict[UUID, str]:
    """Say why each saved policy that still names an old path does, by its ID.

    One that was stored since the run began has the reason it would have had
    then. One that should have moved, and didn't fail to, has none.
    """
    behind_ids = {
        move.user_policy_id
        for move in saved_policies_left_behind(
            databases, now.old_copies, now.saved_policies
        )
    }
    old_copies = {**now.old_copies, **stored.old_copies}
    return {
        saved.id: _reason_not_moved(saved, old_copies[saved.policy_id], outcome)
        for saved in now.saved_policies
        if saved.id not in behind_ids or saved.id in outcome.move_errors
    }


def closing_check(  # noqa: PLR0913  # the databases, what was read before the run, then what it did
    databases: PolicyDatabases,
    records_before: dict[str, dict[Any, Any]],
    stored: StoredOldPaths,
    hash_plan: HashPlan,
    outcome: PathOutcome,
    saved_reports: SavedReportOutcome,
) -> dict[str, Any]:
    """Check both databases after a run.

    ``records_before``, ``stored`` and ``hash_plan`` were read before it.
    No saved report whose report has no run may still use an old copy, unless
    no policy replaces that copy (``KEPT_ON_THE_OLD_COPY``).
    """
    now = read_stored_old_paths(databases)
    reasons = left_reasons(stored, outcome)
    named_now: dict[str, tuple[Collection[Any], Mapping[Any, str]]] = {
        "api_v1_policies": (now.api_v1_policy_ids, reasons.api_v1_policies),
        "api_v2_policies": (now.old_copies, reasons.api_v2_policies),
        "user_policies": (
            [saved.id for saved in now.saved_policies],
            _saved_reasons_now(databases, stored, now, outcome),
        ),
    }
    unexpected = {
        name: [row_id for row_id in ids if row_id not in known]
        for name, (ids, known) in named_now.items()
    }
    records = _records_check(records_before, records_by_policy(databases))
    mappings = _mappings_check(
        databases,
        {
            *hash_plan.to_follow,
            *outcome.rewritten,
            *outcome.followed,
            *(copy.api_v1_policy_id for copy in outcome.new_copies),
        },
    )
    without_runs = _saved_reports_check(databases, now.old_copies, saved_reports)
    return {
        "passed": not (
            outcome.errors
            or outcome.copy_errors
            or outcome.move_errors
            or mappings["wrong"]
            or any(counts["changed_policy"] for counts in records.values())
            or any(unexpected.values())
            or without_runs.keys() - KEPT_ON_THE_OLD_COPY
        ),
        "records_by_policy": records,
        "mappings": mappings,
        "still_naming_an_old_path": {
            name: dict(
                sorted(
                    Counter(known.get(row_id, "unexpected") for row_id in ids).items()
                )
            )
            for name, (ids, known) in named_now.items()
        },
        "unexpected": unexpected,
        "saved_reports_without_runs_on_an_old_copy": without_runs,
    }
