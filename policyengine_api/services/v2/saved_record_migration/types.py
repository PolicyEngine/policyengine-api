"""Types of the one-time migration of saved records' API v1 references (D4 · 1).

Saved reforms, saved reports and saved households that hold only an API v1
reference are given the API v2 record that reference stands for; saved
simulations holding only an API v1 reference are listed. Each row's outcome
is a ``SavedRecordResult``, and a run's is a ``MigrationRun`` with its
closing check.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from uuid import UUID

    from policyengine_api.services.v2.policies.types import (
        LegacyPolicySnapshot,
        LegacyPolicyTranslation,
    )


class SavedRecordKind(StrEnum):
    """A kind of saved record, each a table of rows owned by one user."""

    SAVED_REFORM = "saved_reform"
    SAVED_REPORT = "saved_report"
    SAVED_HOUSEHOLD = "saved_household"
    SAVED_SIMULATION = "saved_simulation"


class RowOutcome(StrEnum):
    """What a run did with one saved record, or, in a dry run, would do.

    ``missing_parameters``: left on its API v1 reference because a policy it
    names sets a parameter the running catalog lacks (A1 · 6), and listed.
    ``every_parameter_missing``: in the second mode, left and listed because
    dropping those parameters leaves nothing the user set (decision (a)).
    ``not_migrated``: a saved simulation, only listed.
    """

    MIGRATED = "migrated"
    MISSING_PARAMETERS = "missing_parameters"
    EVERY_PARAMETER_MISSING = "every_parameter_missing"
    FAILED = "failed"
    NOT_MIGRATED = "not_migrated"


class FailureReason(StrEnum):
    """Why a saved record could not be migrated; it keeps its API v1 reference."""

    V1_RECORD_NOT_FOUND = "v1_record_not_found"
    V1_REPORT_UNREADABLE = "v1_report_unreadable"
    UNKNOWN_REGION = "unknown_region"
    POLICY_NOT_COPYABLE = "policy_not_copyable"
    HOUSEHOLD_NOT_COPYABLE = "household_not_copyable"
    CATALOG_NOT_PUBLISHED = "catalog_not_published"
    REPORT_REFUSED = "report_refused"
    SIMULATION_SERVICE_UNAVAILABLE = "simulation_service_unavailable"
    ROW_CHANGED = "row_changed"
    SAVED_DYNAMIC_NOT_VALID = "saved_dynamic_not_valid"
    UNEXPECTED_ERROR = "unexpected_error"


class V1ReportKind(StrEnum):
    """Whether an API v1 report simulates a region's population or one household."""

    ECONOMY = "economy"
    HOUSEHOLD = "household"


class ApiV2ReportKind(StrEnum):
    """The kind of report the simulation service is asked to find or create."""

    ECONOMY = "economy"
    BUDGET_WINDOW = "budget_window"
    HOUSEHOLD = "household"


@dataclass(frozen=True)
class MigrationOptions:
    """What one run of the command migrates, and how.

    ``apply`` False is a dry run, which writes nothing and calls no other
    service. ``drop_missing_parameters`` is the second mode, for the last run
    (E1 · 4): rows whose policies set parameters the running catalog lacks
    migrate from the parameters that still exist. ``limit`` caps the rows of
    each kind a run takes, oldest first; ``user_ids`` keeps the run to those
    owners' rows, and ``kinds`` to those kinds of saved record. The closing
    check covers the same countries, owners and kinds.
    """

    apply: bool
    drop_missing_parameters: bool = False
    country_ids: tuple[str, ...] = ("uk", "us")
    limit: int | None = None
    user_ids: tuple[UUID, ...] | None = None
    kinds: tuple[SavedRecordKind, ...] = tuple(SavedRecordKind)


@dataclass(frozen=True)
class PendingSavedRecord:
    """A saved record that holds only its API v1 reference, as a run reads it."""

    kind: SavedRecordKind
    row_id: UUID
    # None only for a team report, a saved report with no user. A saved
    # reform always has one, which its saved dynamic takes.
    user_id: UUID | None
    country_id: str
    legacy_id: int
    name: str | None = None
    description: str | None = None
    budget_window_years: int | None = None


@dataclass(frozen=True)
class V1ReportRecord:
    """The fields of an API v1 report output that define the report."""

    country_id: str
    report_id: int
    year: str | None
    simulation_1_id: int
    simulation_2_id: int | None


@dataclass(frozen=True)
class V1SimulationRecord:
    """The fields of an API v1 simulation that define one side of a report."""

    simulation_id: int
    country_id: str
    population_type: str
    population_id: str
    policy_id: int


@dataclass(frozen=True)
class V1ReportDefinition:
    """An API v1 report as API v1's report spec reads it (``ReportSpecService``).

    Simulation 1 is the baseline and simulation 2 the reform. A report of one
    economy simulation names that simulation's policy on both sides; a report
    of one household simulation has no reform. ``region`` is an economy
    report's API v1 region, and ``legacy_household_id`` a household report's
    API v1 household.
    """

    country_id: str
    legacy_report_id: int
    kind: V1ReportKind
    year: int
    region: str | None
    legacy_household_id: int | None
    baseline_policy_id: int
    reform_policy_id: int | None


@dataclass(frozen=True)
class PolicySide:
    """One side of an API v2 report: its policy and dynamic, or neither.

    Neither means current law and no model assumptions beyond the model's
    defaults; a side whose API v1 policy sets only model assumptions names its
    dynamic and no policy (C1 · 35, 9a).
    """

    policy_id: UUID | None
    dynamic_id: UUID | None


@dataclass(frozen=True)
class PolicyMigrationPlan:
    """How one API v1 policy migrates, worked out before anything is written.

    ``missing_parameters`` are the parameters it sets that the running
    catalog lacks, by their current names. ``sets_policy_values`` and
    ``sets_dynamic_values`` say whether the policy and its model assumptions
    keep any value, without the missing parameters in the second mode.
    ``kept_translation`` is, in the second mode, the translation of what is
    kept, stored without an API v1 ID mapping; it is None when the whole API v1 policy
    is copied. ``existing_policy_id`` and ``existing_dynamic_id`` name the
    copy the API v1 policy already maps to, if any.
    """

    snapshot: LegacyPolicySnapshot
    missing_parameters: tuple[str, ...]
    sets_policy_values: bool
    sets_dynamic_values: bool
    kept_translation: LegacyPolicyTranslation | None = None
    existing_policy_id: UUID | None = None
    existing_dynamic_id: UUID | None = None

    @property
    def every_parameter_missing(self) -> bool:
        """Whether the policy set parameters and the catalog lacks all of them."""
        return bool(self.missing_parameters) and not (
            self.sets_policy_values or self.sets_dynamic_values
        )


@dataclass(frozen=True)
class StoredPolicy:
    """The policy, and the dynamic if any, an API v1 policy's values are stored as."""

    policy_id: UUID
    dynamic_id: UUID | None


@dataclass(frozen=True)
class ApiV2ReportDefinition:
    """The report the simulation service is asked to find or create by key.

    An economy or budget-window report names its year and catalog region
    code, and a budget window its size; a household report names its
    household and calculates the household's own year, so it names neither.
    No definition names a dataset or a data source: the region's own dataset
    is used, as for the API v1 report.
    """

    country_id: str
    kind: ApiV2ReportKind
    baseline: PolicySide
    reform: PolicySide | None
    year: int | None
    region_code: str | None
    budget_window_size: int | None
    household_id: UUID | None


class ReportSubmitter(Protocol):
    """Finds or creates a report through the simulation service."""

    def find_or_create_report(self, definition: ApiV2ReportDefinition) -> UUID:
        """Return the ID of the report the simulation service found or created.

        Raise ReportSubmissionRefusedError when the service refuses the
        definition, and ReportSubmissionUnavailableError when it can't answer.
        """
        ...


@dataclass(frozen=True)
class SavedRecordResult:
    """What a run did with one saved record.

    ``api_v2_id`` is the policy, report or household ID the row now
    holds. In a dry run it is the existing copy a saved reform or saved
    household would hold, or None when a run would make a new one, and None
    for a saved report, whose report only a run asks for.
    ``missing_parameters`` lists the parameters the running catalog lacks of a
    row left for them, and ``dropped_parameters`` those the second mode left
    out of a row it migrated. ``notes`` hold facts about a migrated row a
    reviewer should see.
    """

    kind: SavedRecordKind
    row_id: UUID
    country_id: str
    legacy_id: int
    outcome: RowOutcome
    api_v2_id: UUID | None = None
    saved_dynamic_id: UUID | None = None
    missing_parameters: tuple[str, ...] = ()
    dropped_parameters: tuple[str, ...] = ()
    failure_reason: FailureReason | None = None
    failure_detail: str | None = None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class RemainingV1References:
    """The rows of one kind that still hold only an API v1 reference after a run.

    Each is counted once, by what the run did with it: left for missing
    parameters, left because every parameter is missing, failed, not reached
    by the run (beyond its limit, or saved after it read the rows), or, for
    saved simulations, only listed.
    """

    kind: SavedRecordKind
    missing_parameters: int = 0
    every_parameter_missing: int = 0
    failed: int = 0
    not_attempted: int = 0
    not_migrated: int = 0


@dataclass(frozen=True)
class ClosingCheck:
    """The rows left holding only an API v1 reference, by kind, and the verdict.

    It passes when nothing failed and every row left is one the decisions
    leave: rows with missing parameters, and saved simulations.
    """

    remaining: tuple[RemainingV1References, ...]
    passed: bool


@dataclass(frozen=True)
class MigrationRun:
    """One run of the command: its options, each row's result and the check."""

    options: MigrationOptions
    policyengine_version: str
    results: tuple[SavedRecordResult, ...]
    closing_check: ClosingCheck


@dataclass(frozen=True)
class MigratedReportRun:
    """A migrated economy report's newest successful run.

    ``legacy_report_id`` is the API v1 report output a saved report migrated
    from, and ``report_id`` the report it now names.
    """

    country_id: str
    legacy_report_id: int
    report_id: UUID
    report_run_id: UUID
    country_package_version: str


@dataclass(frozen=True)
class V1ReportResult:
    """An API v1 report output's stored result and the package version it ran on.

    ``output`` is the stored JSON as API v1 kept it; ``country_package_version``
    is its latest successful run's, or None when API v1 recorded none.
    """

    output: object
    country_package_version: str | None


@dataclass(frozen=True)
class ReportComparison:
    """One migrated report's budgetary impact, as API v1 stored it and as run since.

    ``relative_difference`` is the run's value minus API v1's, as a fraction of
    API v1's, or None without both values or when API v1's is zero. ``note`` says why
    a value is missing.
    """

    country_id: str
    legacy_report_id: int
    report_id: UUID
    report_run_id: UUID
    api_v1_budgetary_impact: float | None
    api_v1_country_package_version: str | None
    api_v2_budgetary_impact: float | None
    api_v2_country_package_version: str
    relative_difference: float | None
    note: str | None = None


@dataclass(frozen=True)
class SampleComparison:
    """A sample of migrated reports' results next to API v1's, for a person to read."""

    size: int
    country_ids: tuple[str, ...]
    comparisons: tuple[ReportComparison, ...]
