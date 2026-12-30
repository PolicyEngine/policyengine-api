"""What the two APIs' databases hold under old parameter paths.

``rewrite_stored_policies.py paths`` reads it before a run, to know what to
change, and again after one, to check it. Every function here only reads.

The old paths are the UK names that ``canonical_parameter_name`` replaces. An
*old copy* below is an API v2 policy that names one. ``legacy_policy_mappings``
says which API v1 policies it is the copy of, possibly none.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import JSON, func, or_, select, true
from sqlalchemy.orm import aliased
from sqlmodel import col

from policyengine_api.data.v1_models import Policy as V1Policy
from policyengine_api.data.v1_models import ReportOutput as V1ReportOutput
from policyengine_api.data.v1_models import Simulation as V1Simulation
from policyengine_api.data.v1_models import UserPolicy as V1UserPolicy
from policyengine_api.data.v2.models import (
    Dynamic,
    DynamicParameter,
    DynamicParameterValue,
    HouseholdJob,
    LegacyPolicyMapping,
    LegacyUserPolicyMapping,
    Parameter,
    ParameterValue,
    Policy,
    Report,
    Simulation,
    UserPolicy,
)
from policyengine_api.dynamic_parameters import (
    UK_OLD_LABOUR_SUPPLY_PREFIX,
    UK_OLD_NATIONAL_INSURANCE_PATHS,
    ConflictingParameterSpellingsError,
    canonical_parameter_name,
    with_current_parameter_names,
)
from policyengine_api.services.v2.dynamics.database_connectors.reads import (
    read_dynamic_parameter_values_with_names,
)
from policyengine_api.services.v2.policies.database_connectors.reads import (
    read_parameter_values_with_names,
)
from policyengine_api.services.v2.policies.transformations import (
    canonical_json,
    parse_legacy_period,
)
from policyengine_api.services.v2.policies.validators import (
    LegacyPolicyTranslationError,
)
from policyengine_api.utils import hash_object
from scripts.saved_reports_on_old_copies import (
    RunCounts,
    run_counts,
    saved_reports_naming,
)
from scripts.stored_row_rewrites import RewriteDatabase

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy import ColumnElement
    from sqlalchemy.orm import Mapped, sessionmaker
    from sqlalchemy.orm import Session as OrmSession
    from sqlmodel import Session

    from policyengine_api.supported_countries import SupportedCountryId

    # A parameter's name, a value's first and last dates, and it as JSON text.
    PolicyValue = tuple[str, datetime, datetime | None, str]
    PolicyValues = frozenset[PolicyValue]

UK: Final = "uk"
US: Final = "us"
# How many policies one statement names.
READ_SIZE = 500
# The two names of the US payroll tax's current-law cap, which a later change to
# policyengine-us removes. The second is a dynamic parameter.
PAYROLL_CAP_PARAMETERS = (
    "gov.contrib.ssa.owners_draw.current_law_cap",
    "gov.simulation.employer_payroll_tax_incidence.current_law_cap",
)


@dataclass(frozen=True)
class PolicyDatabases:
    """The two APIs' databases, and the .py version whose catalog new copies use.

    ``environment`` names the API v2 database's environment, such as
    ``staging``, and ``api_v1_instance`` the server that holds API v1's.
    """

    v1_sessions: sessionmaker[OrmSession]
    v2_sessions: sessionmaker[Session]
    running_policyengine_version: str
    environment: str
    api_v1_instance: str

    @property
    def names(self) -> dict[str, str]:
        """Name both databases, as a backup file does."""
        return {"api_v1": self.api_v1_instance, "api_v2": self.environment}

    @property
    def v1(self) -> RewriteDatabase:
        """Describe API v1's database, whose tables declare no foreign keys."""
        return RewriteDatabase(
            name="api_v1",
            sessions=self.v1_sessions,
            mapped_class=V1Policy,
            declares_foreign_keys=False,
        )

    @property
    def v2(self) -> RewriteDatabase:
        """Describe API v2's database."""
        return RewriteDatabase(
            name="api_v2",
            sessions=self.v2_sessions,
            mapped_class=Policy,
            declares_foreign_keys=True,
        )


@dataclass(frozen=True)
class SavedPolicy:
    """A row of API v2's ``user_policies`` that names an old copy.

    ``api_v1_policy_ids`` holds the API v1 policies it belongs to: the one its
    ``legacy_policy_id`` names, and the reform of the API v1 saved policy that
    ``legacy_user_policy_mappings`` says it was copied from.
    """

    id: UUID
    policy_id: UUID
    api_v1_policy_ids: frozenset[int]


@dataclass(frozen=True)
class CopyMapping:
    """A row of ``legacy_policy_mappings``: an API v1 policy's copy in API v2."""

    policy_id: UUID
    dynamic_id: UUID | None
    source_policy_hash: str


@dataclass(frozen=True)
class SavedPolicyMove:
    """A saved policy that still names an old copy, and the copy to name instead."""

    user_policy_id: UUID
    old_policy_id: UUID
    new_policy_id: UUID


@dataclass(frozen=True)
class StoredOldPaths:
    """What names an old path.

    ``conflicts`` holds the API v1 policies that give one parameter different
    values under its two names, with those names. ``old_copies`` holds each old
    copy's API v1 policies.
    """

    api_v1_policy_ids: list[int]
    conflicts: dict[int, tuple[str, str]]
    old_copies: dict[UUID, list[int]]
    saved_policies: list[SavedPolicy]


@dataclass(frozen=True)
class HashPlan:
    """The rows of ``legacy_policy_mappings`` whose source hash a run looks at.

    Each is named by its API v1 policy's ID. ``to_follow`` gets the API v1
    policy's new hash, if it still holds the one here: the mappings of the
    policies to rewrite, and those that a stopped run left behind.
    ``with_another_hash`` is left: its hash isn't its API v1 policy's, and
    neither are its copy's values. ``with_other_values`` is the part of
    ``to_follow`` whose copy's values aren't its API v1 policy's.
    """

    to_follow: dict[int, str]
    with_another_hash: list[int]
    with_other_values: list[int]


def in_parts(items: Collection[Any]) -> Iterator[Sequence[Any]]:
    """Yield the items in lists of at most ``READ_SIZE``."""
    listed = list(items)
    for start in range(0, len(listed), READ_SIZE):
        yield listed[start : start + READ_SIZE]


def names_an_old_path(parameter_name: str) -> bool:
    """Return whether a UK policy's parameter name is an old one."""
    return canonical_parameter_name(UK, parameter_name) != parameter_name


def _is_old_name(name: Mapped[str]) -> ColumnElement[bool]:
    """Return ``names_an_old_path`` as a condition on a column."""
    return or_(
        name.in_(UK_OLD_NATIONAL_INSURANCE_PATHS),
        name.startswith(UK_OLD_LABOUR_SUPPLY_PREFIX, autoescape=True),
    )


def _v1_policies_naming(
    v1_sessions: sessionmaker[OrmSession],
    country_id: SupportedCountryId,
    is_named: Callable[[str], bool],
) -> list[int]:
    """Return the IDs of the country's API v1 policies that set such a parameter."""
    statement = (
        select(V1Policy.id, func.json_keys(V1Policy.policy_json, type_=JSON))
        .where(V1Policy.country_id == country_id)
        .order_by(V1Policy.id)
    )
    with v1_sessions() as session:
        return [
            policy_id
            for policy_id, names in session.execute(statement).tuples()
            if any(is_named(name) for name in names or ())
        ]


def _v2_policies_naming(
    session: Session, country_id: SupportedCountryId, condition: ColumnElement[bool]
) -> list[UUID]:
    """Return the IDs of the country's API v2 policies with such a parameter."""
    return list(
        session.scalars(
            select(col(Policy.id))
            .join(ParameterValue, col(ParameterValue.policy_id) == col(Policy.id))
            .join(Parameter, col(Parameter.id) == col(ParameterValue.parameter_id))
            .where(col(Policy.country_id) == country_id, condition)
            .distinct()
            .order_by(col(Policy.id))
        )
    )


def _v2_dynamics_naming(
    session: Session, country_id: SupportedCountryId, condition: ColumnElement[bool]
) -> list[UUID]:
    """Return the IDs of the country's API v2 dynamics with such a parameter."""
    return list(
        session.scalars(
            select(col(Dynamic.id))
            .join(
                DynamicParameterValue,
                col(DynamicParameterValue.dynamic_id) == col(Dynamic.id),
            )
            .join(
                DynamicParameter,
                col(DynamicParameter.id)
                == col(DynamicParameterValue.dynamic_parameter_id),
            )
            .where(col(Dynamic.country_id) == country_id, condition)
            .distinct()
            .order_by(col(Dynamic.id))
        )
    )


def read_v1_policies(
    v1_sessions: sessionmaker[OrmSession],
    country_id: SupportedCountryId,
    policy_ids: Collection[int],
) -> dict[int, V1Policy]:
    """Return the country's API v1 policies with these IDs, by ID."""
    policies: dict[int, V1Policy] = {}
    with v1_sessions() as session:
        for ids in in_parts(policy_ids):
            policies.update(
                (policy.id, policy)
                for policy in session.scalars(
                    select(V1Policy).where(
                        V1Policy.country_id == country_id, V1Policy.id.in_(ids)
                    )
                )
            )
    return policies


def read_saved_policies(
    databases: PolicyDatabases,
    country_id: SupportedCountryId,
    policy_ids: Collection[UUID] | None = None,
) -> list[SavedPolicy]:
    """Return the saved policies that name one of these API v2 policies, or any."""
    statement = (
        select(
            col(UserPolicy.id),
            col(UserPolicy.policy_id),
            col(UserPolicy.legacy_policy_id),
            col(LegacyUserPolicyMapping.legacy_user_policy_id),
        )
        .outerjoin(
            LegacyUserPolicyMapping,
            col(LegacyUserPolicyMapping.user_policy_id) == col(UserPolicy.id),
        )
        .where(
            col(UserPolicy.country_id) == country_id,
            true() if policy_ids is None else col(UserPolicy.policy_id).in_(policy_ids),
        )
        .order_by(col(UserPolicy.id))
    )
    with databases.v2_sessions() as v2_session:
        rows = v2_session.execute(statement).tuples().all()
    reform_ids: dict[int, int] = {}
    with databases.v1_sessions() as v1_session:
        for ids in in_parts([row[3] for row in rows if row[3] is not None]):
            reform_ids.update(
                v1_session.execute(
                    select(V1UserPolicy.id, V1UserPolicy.reform_id).where(
                        V1UserPolicy.country_id == country_id, V1UserPolicy.id.in_(ids)
                    )
                )
                .tuples()
                .all()
            )
    return [
        SavedPolicy(
            id=saved_id,
            policy_id=policy_id,
            api_v1_policy_ids=frozenset(
                owner_id
                for owner_id in (legacy_policy_id, reform_ids.get(v1_saved_id))
                if owner_id is not None
            ),
        )
        for saved_id, policy_id, legacy_policy_id, v1_saved_id in rows
    ]


def read_mappings(
    v2_sessions: sessionmaker[Session], country_id: SupportedCountryId
) -> dict[int, CopyMapping]:
    """Return the country's copies by their API v1 policy's ID."""
    statement = (
        select(
            col(LegacyPolicyMapping.legacy_policy_id),
            col(LegacyPolicyMapping.policy_id),
            col(LegacyPolicyMapping.dynamic_id),
            col(LegacyPolicyMapping.source_policy_hash),
        )
        .where(col(LegacyPolicyMapping.country_id) == country_id)
        .order_by(col(LegacyPolicyMapping.legacy_policy_id))
    )
    with v2_sessions() as session:
        return {
            legacy_policy_id: CopyMapping(policy_id, dynamic_id, source_policy_hash)
            for legacy_policy_id, policy_id, dynamic_id, source_policy_hash in (
                session.execute(statement).tuples()
            )
        }


def _conflicts(
    v1_sessions: sessionmaker[OrmSession], policy_ids: Collection[int]
) -> dict[int, tuple[str, str]]:
    """Return the policies whose two names of one parameter disagree."""
    conflicts: dict[int, tuple[str, str]] = {}
    for ids in in_parts(policy_ids):
        for policy_id, policy in sorted(read_v1_policies(v1_sessions, UK, ids).items()):
            try:
                with_current_parameter_names(UK, policy.policy_json)
            except ConflictingParameterSpellingsError as error:
                conflicts[policy_id] = error.parameter_names
    return conflicts


def read_stored_old_paths(databases: PolicyDatabases) -> StoredOldPaths:
    """Read everything that names an old path now."""
    api_v1_policy_ids = _v1_policies_naming(
        databases.v1_sessions, UK, names_an_old_path
    )
    with databases.v2_sessions() as session:
        old_copy_ids = _v2_policies_naming(
            session, UK, _is_old_name(col(Parameter.name))
        )
    old_copies: dict[UUID, list[int]] = {policy_id: [] for policy_id in old_copy_ids}
    for legacy_policy_id, mapping in read_mappings(databases.v2_sessions, UK).items():
        if mapping.policy_id in old_copies:
            old_copies[mapping.policy_id].append(legacy_policy_id)
    return StoredOldPaths(
        api_v1_policy_ids=api_v1_policy_ids,
        conflicts=_conflicts(databases.v1_sessions, api_v1_policy_ids),
        old_copies=old_copies,
        saved_policies=read_saved_policies(databases, UK, old_copy_ids),
    )


def _values_of_v1_policy(
    country_id: SupportedCountryId, policy_json: object
) -> PolicyValues | None:
    """Return an API v1 policy's values under current names, as its copy holds them.

    None for a policy that can't have a copy: its names or periods are invalid.
    """
    if not isinstance(policy_json, dict):
        return None
    try:
        current: dict[str, Any] = with_current_parameter_names(country_id, policy_json)
        return frozenset(
            (name, *parse_legacy_period(period), canonical_json(value))
            for name, values in current.items()
            for period, value in values.items()
        )
    except (
        AttributeError,
        ConflictingParameterSpellingsError,
        LegacyPolicyTranslationError,
    ):
        return None


def _last_ending(values: Iterable[PolicyValue]) -> PolicyValues:
    """Keep the one that ends last of equal values from one start date.

    A copy that names a parameter by both its names can have two, and the merge
    of the two names keeps that one.
    """
    ends: dict[tuple[str, datetime, str], datetime | None] = {}
    for name, start, end, value_json in values:
        key = (name, start, value_json)
        known_end = ends.setdefault(key, end)
        ends[key] = None if known_end is None or end is None else max(known_end, end)
    return frozenset(
        (name, start, end, value_json)
        for (name, start, value_json), end in ends.items()
    )


def copies_values(
    session: Session, mappings: Collection[CopyMapping], name_of: Callable[[str], str]
) -> dict[UUID, PolicyValues]:
    """Return the values of each copy's policy and dynamic, by its ID.

    ``name_of`` gives the name under which a stored parameter's values count.
    """
    policy_ids = {mapping.policy_id for mapping in mappings}
    dynamic_ids = {
        mapping.dynamic_id for mapping in mappings if mapping.dynamic_id is not None
    }
    values: dict[Any, list[tuple[str, Any]]] = {
        row_id: [] for row_id in policy_ids | dynamic_ids
    }
    for value, name in read_parameter_values_with_names(session, list(policy_ids)):
        values[value.policy_id].append((name_of(name), value))
    for dynamic_value, name in read_dynamic_parameter_values_with_names(
        session, list(dynamic_ids)
    ):
        values[dynamic_value.dynamic_id].append((name_of(name), dynamic_value))
    return {
        row_id: _last_ending(
            (name, value.start_date, value.end_date, canonical_json(value.value_json))
            for name, value in named_values
        )
        for row_id, named_values in values.items()
    }


def policies_with_their_copys_values(
    databases: PolicyDatabases,
    country_id: SupportedCountryId,
    mappings: dict[int, CopyMapping],
    *,
    old_names_are_equal: bool,
) -> set[int]:
    """Return the API v1 policies whose copy sets the same values.

    A copy is an API v2 policy and dynamic, and the parameters' names count.
    With ``old_names_are_equal``, a copy's old name counts as its current one.
    """

    def name_of(stored_name: str) -> str:
        if old_names_are_equal:
            return canonical_parameter_name(country_id, stored_name)
        return stored_name

    equal_ids: set[int] = set()
    for legacy_policy_ids in in_parts(mappings):
        part = {policy_id: mappings[policy_id] for policy_id in legacy_policy_ids}
        policies = read_v1_policies(databases.v1_sessions, country_id, part)
        with databases.v2_sessions() as session:
            values = copies_values(session, part.values(), name_of)
        for policy_id, policy in policies.items():
            mapping = part[policy_id]
            copied_values = values[mapping.policy_id]
            if mapping.dynamic_id is not None:
                copied_values |= values[mapping.dynamic_id]
            if copied_values == _values_of_v1_policy(country_id, policy.policy_json):
                equal_ids.add(policy_id)
    return equal_ids


def read_v1_hashes(
    v1_sessions: sessionmaker[OrmSession], country_id: SupportedCountryId
) -> dict[int, str]:
    """Return the hash of each of the country's API v1 policies, by ID."""
    statement = select(V1Policy.id, V1Policy.policy_hash).where(
        V1Policy.country_id == country_id
    )
    with v1_sessions() as session:
        return dict(session.execute(statement).tuples().all())


def hashes_under_current_names(
    databases: PolicyDatabases, policy_ids: Collection[int]
) -> dict[int, str]:
    """Return the hash that each of these API v1 policies has once it is rewritten."""
    policies = read_v1_policies(databases.v1_sessions, UK, policy_ids)
    return {
        policy_id: hash_object(with_current_parameter_names(UK, policy.policy_json))
        for policy_id, policy in policies.items()
    }


def plan_hashes(databases: PolicyDatabases, stored: StoredOldPaths) -> HashPlan:
    """Choose the mappings that get their API v1 policy's new hash."""
    hashes = read_v1_hashes(databases.v1_sessions, UK)
    to_rewrite = set(stored.api_v1_policy_ids) - stored.conflicts.keys()
    looked_at = {
        policy_id: mapping
        for policy_id, mapping in read_mappings(databases.v2_sessions, UK).items()
        if policy_id in hashes
        and (policy_id in to_rewrite or mapping.source_policy_hash != hashes[policy_id])
    }
    equal_ids = policies_with_their_copys_values(
        databases, UK, looked_at, old_names_are_equal=True
    )
    to_follow = {
        policy_id: mapping.source_policy_hash
        for policy_id, mapping in looked_at.items()
        if mapping.source_policy_hash == hashes[policy_id] or policy_id in equal_ids
    }
    return HashPlan(
        to_follow=to_follow,
        with_another_hash=[
            policy_id for policy_id in looked_at if policy_id not in to_follow
        ],
        with_other_values=[
            policy_id for policy_id in to_follow if policy_id not in equal_ids
        ],
    )


def mappings_with_another_hash(databases: PolicyDatabases) -> list[int]:
    """Return the API v1 policies whose mapping doesn't have their hash."""
    hashes = read_v1_hashes(databases.v1_sessions, UK)
    return [
        policy_id
        for policy_id, mapping in read_mappings(databases.v2_sessions, UK).items()
        if mapping.source_policy_hash != hashes.get(policy_id, "")
    ]


def saved_policies_left_behind(
    databases: PolicyDatabases,
    old_policy_ids: Collection[UUID],
    saved_policies: Collection[SavedPolicy],
    *,
    copied_ids: Collection[int] = (),
) -> list[SavedPolicyMove]:
    """Find the saved policies that name another copy than their API v1 policy has.

    The copy that each names sets the values of the API v1 policy that it
    belongs to, while that policy's mapping names another, which isn't one of
    ``old_policy_ids``. One that names a copy with other values is left out:
    its owner chose another policy. ``copied_ids`` holds the API v1 policies
    that a planned run is to copy again, whose mappings still name an old copy.
    """
    mappings = {
        policy_id: mapping
        for policy_id, mapping in read_mappings(databases.v2_sessions, UK).items()
        if mapping.policy_id not in old_policy_ids or policy_id in copied_ids
    }
    old_copies: dict[UUID, dict[int, CopyMapping]] = {}
    for saved in saved_policies:
        for policy_id in saved.api_v1_policy_ids & mappings.keys():
            if mappings[policy_id].policy_id == saved.policy_id:
                continue
            old_copies.setdefault(saved.policy_id, {})[policy_id] = replace(
                mappings[policy_id], policy_id=saved.policy_id
            )
    equal_ids = {
        old_policy_id: policies_with_their_copys_values(
            databases, UK, copied, old_names_are_equal=True
        )
        for old_policy_id, copied in old_copies.items()
    }
    moves = []
    for saved in saved_policies:
        new_policy_ids = {
            mappings[policy_id].policy_id
            for policy_id in saved.api_v1_policy_ids
            & equal_ids.get(saved.policy_id, set())
        }
        if len(new_policy_ids) == 1:
            moves.append(
                SavedPolicyMove(saved.id, saved.policy_id, new_policy_ids.pop())
            )
    return moves


def saved_policies_on_another_copy(databases: PolicyDatabases) -> list[UUID]:
    """Return the saved policies that name another copy than their API v1 policy has."""
    moves = saved_policies_left_behind(
        databases, (), read_saved_policies(databases, UK)
    )
    return [move.user_policy_id for move in moves]


def records_by_policy(databases: PolicyDatabases) -> dict[str, dict[Any, Any]]:
    """Return the policy of every calculated record, by the record's ID.

    An API v1 report names its policies through its two simulations.
    """
    first_simulation, second_simulation = aliased(V1Simulation), aliased(V1Simulation)
    api_v1_reports = (
        select(
            V1ReportOutput.id, first_simulation.policy_id, second_simulation.policy_id
        )
        .outerjoin(
            first_simulation, first_simulation.id == V1ReportOutput.simulation_1_id
        )
        .outerjoin(
            second_simulation, second_simulation.id == V1ReportOutput.simulation_2_id
        )
    )
    records: dict[str, dict[Any, Any]] = {}
    with databases.v2_sessions() as v2_session:
        for name, model in (
            ("reports", Report),
            ("simulations", Simulation),
            ("household_jobs", HouseholdJob),
        ):
            statement = select(col(model.id), col(model.policy_id))
            records[name] = dict(v2_session.execute(statement).tuples().all())
    with databases.v1_sessions() as v1_session:
        records["api_v1_reports"] = {
            report_id: policy_ids
            for report_id, *policy_ids in v1_session.execute(api_v1_reports)
        }
    return records


def _records_naming(
    rows: Iterator[tuple[Any, ...]], policy_ids: Collection[UUID]
) -> list[dict[str, Any]]:
    return [
        {"id": record_id, "policy_ids": sorted(named, key=str)}
        for record_id, *record_policy_ids in rows
        if (named := set(record_policy_ids) & set(policy_ids))
    ]


def records_naming(
    v2_sessions: sessionmaker[Session], policy_ids: Collection[UUID]
) -> dict[str, list[dict[str, Any]]]:
    """List the reports, simulations and household jobs that use these policies.

    A report uses its own policy and its two simulations'. Each report also
    gives how many runs of each kind it has, how many of them failed, and the
    saved reports that name it.
    """
    baseline, reform = aliased(Simulation), aliased(Simulation)
    reports = (
        select(
            col(Report.id),
            col(Report.policy_id),
            col(baseline.policy_id),
            col(reform.policy_id),
        )
        .outerjoin(baseline, col(baseline.id) == col(Report.baseline_simulation_id))
        .outerjoin(reform, col(reform.id) == col(Report.reform_simulation_id))
        .where(
            or_(
                *(
                    policy_id.in_(policy_ids)
                    for policy_id in (
                        col(Report.policy_id),
                        col(baseline.policy_id),
                        col(reform.policy_id),
                    )
                )
            )
        )
        .order_by(col(Report.id))
    )
    with v2_sessions() as session:
        named_reports = _records_naming(session.execute(reports).tuples(), policy_ids)
        report_ids = [report["id"] for report in named_reports]
        counts = run_counts(session, report_ids)
        saved = saved_reports_naming(session, report_ids)
        return {
            "reports": [
                report
                | asdict(counts.get(report["id"], RunCounts()))
                | {"user_report_ids": [row.id for row in saved.get(report["id"], ())]}
                for report in named_reports
            ],
            **{
                name: _records_naming(
                    session.execute(
                        select(col(model.id), col(model.policy_id))
                        .where(col(model.policy_id).in_(policy_ids))
                        .order_by(col(model.id))
                    ).tuples(),
                    policy_ids,
                )
                for name, model in (
                    ("simulations", Simulation),
                    ("household_jobs", HouseholdJob),
                )
            },
        }


def dynamics_naming_an_old_path(v2_sessions: sessionmaker[Session]) -> list[UUID]:
    """Return the UK dynamics that name an old path: none, as catalogs have none."""
    with v2_sessions() as session:
        return _v2_dynamics_naming(
            session, UK, _is_old_name(col(DynamicParameter.name))
        )


def policies_naming_a_payroll_cap(databases: PolicyDatabases) -> dict[str, list[Any]]:
    """Return the US policies and dynamics that name either copy of the payroll cap."""
    with databases.v2_sessions() as session:
        policies = _v2_policies_naming(
            session, US, col(Parameter.name).in_(PAYROLL_CAP_PARAMETERS)
        )
        dynamics = _v2_dynamics_naming(
            session, US, col(DynamicParameter.name).in_(PAYROLL_CAP_PARAMETERS)
        )
    return {
        "api_v1_policies": _v1_policies_naming(
            databases.v1_sessions, US, PAYROLL_CAP_PARAMETERS.__contains__
        ),
        "api_v2_policies": policies,
        "api_v2_dynamics": dynamics,
    }
