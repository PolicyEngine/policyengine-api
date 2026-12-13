"""Status, request and result types of the economy service, and its limits."""

from dataclasses import dataclass
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field

from policyengine_api.gcp_logging import logger
from policyengine_api.libs.simulation_entrypoint import SimulationRunProgress
from policyengine_api.services.economic_impact_request import LocalAreaBreakdown
from policyengine_api.services.economy_policy_values import UnreadablePolicies
from policyengine_api.spm import SPMSelection
from policyengine_api.utils import budget_window as budget_window_utils

UNREADABLE_POLICY_LOG_MESSAGE = (
    "Refused economic impact request for a stored policy that simulations can't read"
)
"""Logged at WARNING when a request is refused for an unreadable stored policy.

The daily telemetry error report groups records at ERROR or above. The routes
answer such a request with 422, a client error, so it forms no error group.
"""


def log_skipped_policy_check(error: Exception) -> None:
    """Log at WARNING that a stored failure is replayed without checking its policies.

    The stored policies couldn't be read, as during a database outage. The
    failure is replayed as before the check existed.
    """
    logger.log_struct(
        {
            "message": (
                "Could not check the stored policies before replaying a stored "
                "economic impact failure"
            ),
            "error_type": type(error).__name__,
        },
        severity="WARNING",
    )


def _log_unreadable_policies(unreadable_policies: UnreadablePolicies) -> None:
    logger.log_struct(
        {
            "message": UNREADABLE_POLICY_LOG_MESSAGE,
            "policy_ids": ", ".join(map(str, unreadable_policies.policy_ids)),
            "invalid_entries": unreadable_policies.invalid_entry_count,
        },
        severity="WARNING",
    )


class ImpactAction(Enum):
    """What to do with an economic impact request, given its stored calculation."""

    COMPLETED = "completed"
    FAILED = "failed"
    COMPUTING = "computing"
    CREATE = "create"


class ImpactStatus(Enum):
    """Enum for the status of an economic impact calculation."""

    COMPUTING = "computing"
    OK = "ok"
    ERROR = "error"


COMPLETE_STATUSES = [ImpactStatus.OK.value, ImpactStatus.ERROR.value]
COMPUTING_STATUS = ImpactStatus.COMPUTING.value
BUDGET_WINDOW_MAX_ACTIVE_YEARS = budget_window_utils.BUDGET_WINDOW_MAX_ACTIVE_YEARS
BUDGET_WINDOW_MAX_YEARS = budget_window_utils.BUDGET_WINDOW_MAX_YEARS
BUDGET_WINDOW_MAX_END_YEAR = budget_window_utils.BUDGET_WINDOW_MAX_END_YEAR
BUDGET_WINDOW_SUBMISSION_VALIDATION_ERROR_STATUS_CODES = {400, 422}
# Statuses with which the simulation API refuses a breakdown it cannot run:
# 400 from a gateway whose routed .py release does not declare breakdowns, and
# 422 from an entry deployment that does not know the field.
LOCAL_AREA_BREAKDOWN_REFUSAL_STATUS_CODES = frozenset({400, 422})
# How long the error of a failed local-area breakdown or US state job is
# returned before the next request may submit a new job. Both run on large
# local-area datasets, where a timeout or memory failure may not repeat. The
# app offers Retry for a UK breakdown, and will offer it for each state it runs
# for a US nationwide report's congressional districts. Short, so Retry works
# soon, but long enough that a client retrying on every 502 does not start a
# run on that dataset each time. Every other failed job's error is kept for the
# cache lifetime of 30 days.
RETRYABLE_FAILURE_SECONDS = 120
# How long after a failure is recorded a DELETE on the economy URL may remove
# it, so the next request submits a new job. Any stored failure can be
# removed, but not at once: a client that deletes and requests again on every
# failed answer would otherwise start a new run each time.
FAILED_IMPACT_DELETE_LOCKOUT_SECONDS = 10
_DELETE_RETRY_NOTE = (
    f"or {FAILED_IMPACT_DELETE_LOCKOUT_SECONDS} seconds after it by first sending "
    "DELETE to this URL."
)
LOCAL_AREA_BREAKDOWN_RETRY_NOTE = (
    "A new local-area breakdown can be requested "
    f"{RETRYABLE_FAILURE_SECONDS // 60} minutes after this failure, "
    f"{_DELETE_RETRY_NOTE}"
)
US_STATE_RETRY_NOTE = (
    "A new run for this state can be requested "
    f"{RETRYABLE_FAILURE_SECONDS // 60} minutes after this failure, "
    f"{_DELETE_RETRY_NOTE}"
)
# How many times a DELETE selects the stored record again when that record
# changed between being selected and being removed.
FAILED_IMPACT_DELETE_ATTEMPTS = 3
# The telemetry simulation_kind of a breakdown run. The simulation API's
# telemetry envelope forbids extra fields, so the run is marked here rather
# than by a new field; geography_type and geography_code still name its region.
LOCAL_AREA_BREAKDOWN_SIMULATION_KIND = "local_area_breakdown"
# The version of the local-area breakdown result that a breakdown request's
# options hash names, as breakdown_schema. A breakdown result cached under an
# earlier version, or before the hash named one, is not served, and the next
# request computes it again. Requests without a breakdown have no such field,
# so their hashes and cache entries don't change. Raise it when the simulation
# API's local-area result gains or changes fields, since a simulation API
# deploy that keeps the same .py version doesn't change any other part of the
# cache identity.
# 2: each level lists the ONS codes of the areas the run estimated but
# disclosure control withheld (PolicyEngine/policyengine-sim-api#968).
LOCAL_AREA_BREAKDOWN_RESULT_SCHEMA_VERSION = 2
BUDGET_WINDOW_CLAIM_ATTEMPTS = 3
REFORM_IMPACT_START_CLAIM_ATTEMPTS = 3
# A budget-window progress message names this many computing years and counts
# the rest.
BUDGET_WINDOW_LISTED_COMPUTING_YEARS = 2


@dataclass(frozen=True)
class BudgetWindowYearProgress:
    """Which years of a budget window are completed, computing and still queued."""

    completed_years: list[str]
    computing_years: list[str]
    queued_years: list[str]


@dataclass(frozen=True)
class RuntimeBundleIdentity:
    """The dataset and package versions that an options hash identifies.

    ``runtime_app_name`` names the resolved simulation worker once it is known.
    """

    dataset: str
    model_version: str | None
    policyengine_version: str | None = None
    data_version: str | None = None
    runtime_app_name: str | None = None


@dataclass(frozen=True)
class ImpactPolicies:
    """The stored JSON of the baseline and reform policies that an impact compares."""

    baseline: dict[str, Any]
    reform: dict[str, Any]


class SimulationOptions(BaseModel):
    """The job payload sent to the Simulation entrypoint for one economy simulation."""

    spm: SPMSelection | None = None
    country: str
    scope: Literal["macro", "household"] = "macro"
    reform: dict[str, Any]
    baseline: dict[str, Any]
    time_period: str | int
    include_cliffs: bool = False
    region: str
    model_version: str | None = None
    policyengine_version: str | None = None
    # Left out of the payload unless set, so national submissions are unchanged.
    breakdown: LocalAreaBreakdown | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class EconomicImpactSetupOptions(BaseModel):
    """One resolved economic impact request.

    It holds the request's cache identity, the runtime bundle versions and the
    submission claim token that guards against duplicate simulation jobs.
    """

    submission_claim_id: str
    observability_id: str | None = None
    country_id: str
    reform_policy_id: int
    baseline_policy_id: int
    region: str
    dataset: str
    time_period: str
    options: dict
    api_version: str
    target: Literal["general", "cliff"]
    model_version: str | None = None
    policyengine_version: str | None = None
    data_version: str | None = None
    runtime_app_name: str | None = None
    options_hash: str | None = None


class EconomicImpactResult(BaseModel):
    """The status of an economic impact calculation and, once complete, its result.

    ``data`` holds the reform impact JSON when the status is ok, and ``message``
    explains an error. For an error, ``retry_after_seconds`` is how long the
    stored failure is still returned: once it has passed, a request finds no
    record and submits a new job. It is the longest wait, since a deploy that
    changes the versions or worker app a request resolves to stops the record
    being found sooner. It is None when no failure is stored, the next request
    would answer from a newer job, or the failure's lifetime cannot be read.
    ``delete_after_seconds`` is how long until a DELETE may remove the stored
    failure, 0 once it may; it is None whenever ``retry_after_seconds`` is.
    ``unreadable_policies`` is set when the request was refused, with no job
    started and no stored failure replayed, because a stored policy holds
    period keys or values simulations can't read; the route answers 422.
    """

    status: ImpactStatus
    data: dict | None = None
    message: str | None = None
    retry_after_seconds: int | None = None
    delete_after_seconds: int | None = None
    unreadable_policies: UnreadablePolicies | None = None
    # Stage fields and expected and elapsed times relayed from the Simulation
    # Entrypoint while computing.
    # Kept out of to_dict(); the route adds them only when present.
    run_progress: SimulationRunProgress | None = None

    model_config = {"frozen": True}  # Make model immutable

    def to_dict(self) -> dict[str, str | dict | int | None]:
        """Convert the EconomicImpactResult to a dictionary."""
        return {
            "status": self.status.value,
            "data": self.data,
            "message": self.message,
            "retry_after_seconds": self.retry_after_seconds,
            "delete_after_seconds": self.delete_after_seconds,
        }

    @classmethod
    def completed(cls, data: dict) -> "EconomicImpactResult":
        """Create an EconomicImpactResult for a completed impact calculation."""
        return cls(status=ImpactStatus.OK, data=data)

    @classmethod
    def computing(
        cls, run_progress: SimulationRunProgress | None = None
    ) -> "EconomicImpactResult":
        """Create an EconomicImpactResult for a computing impact calculation."""
        return cls(status=ImpactStatus.COMPUTING, data=None, run_progress=run_progress)

    @classmethod
    def error(
        cls,
        message: str,
        *,
        retry_after_seconds: int | None = None,
        delete_after_seconds: int | None = None,
    ) -> "EconomicImpactResult":
        """Create an EconomicImpactResult for an error in the impact calculation."""
        logger.log_struct({"message": message}, severity="ERROR")
        return cls(
            status=ImpactStatus.ERROR,
            data=None,
            message=message,
            retry_after_seconds=retry_after_seconds,
            delete_after_seconds=delete_after_seconds,
        )

    @classmethod
    def refused_for_unreadable_policies(
        cls, unreadable_policies: UnreadablePolicies
    ) -> "EconomicImpactResult":
        """Refuse a request whose stored policies simulations can't read.

        Logged at WARNING, not ERROR: the route answers 422, a client error.
        """
        _log_unreadable_policies(unreadable_policies)
        return cls(
            status=ImpactStatus.ERROR,
            message=unreadable_policies.message,
            unreadable_policies=unreadable_policies,
        )


class FailedImpactDeletionOutcome(Enum):
    """What a DELETE on the economy URL did with the stored record it selected."""

    DELETED = "deleted"
    LOCKED = "locked"
    NOT_A_FAILURE = "not_a_failure"
    NOT_FOUND = "not_found"


@dataclass(frozen=True)
class FailedImpactDeletion:
    """The outcome of a DELETE on the economy URL, with its message.

    ``delete_after_seconds`` is set only when the failure is too recent to
    remove: the whole seconds, rounded up, until it may be.
    """

    outcome: FailedImpactDeletionOutcome
    message: str | None = None
    delete_after_seconds: int | None = None

    @classmethod
    def deleted(cls) -> "FailedImpactDeletion":
        """Report that the stored failure and its index entries were removed."""
        return cls(FailedImpactDeletionOutcome.DELETED)

    @classmethod
    def locked(cls, delete_after_seconds: int) -> "FailedImpactDeletion":
        """Report a stored failure too recent to remove, and when it may be."""
        return cls(
            FailedImpactDeletionOutcome.LOCKED,
            message=(
                "This failure was recorded less than "
                f"{FAILED_IMPACT_DELETE_LOCKOUT_SECONDS} seconds ago, so it was not "
                f"deleted. It can be deleted in {delete_after_seconds} seconds."
            ),
            delete_after_seconds=delete_after_seconds,
        )

    @classmethod
    def not_a_failure(cls, status: str) -> "FailedImpactDeletion":
        """Report a stored record that is computing or complete, which stays."""
        return cls(
            FailedImpactDeletionOutcome.NOT_A_FAILURE,
            message=(
                f"The stored economic impact is {status}, not a failure, so it "
                "was not deleted."
            ),
        )

    @classmethod
    def not_found(cls) -> "FailedImpactDeletion":
        """Report that no record is stored for the request, or it expired."""
        return cls(
            FailedImpactDeletionOutcome.NOT_FOUND,
            message="No economic impact is stored for this request.",
        )


class BudgetWindowEconomicImpactResult(BaseModel):
    """Model for a batch budget-window economic impact response."""

    status: ImpactStatus
    data: dict | None = None
    progress: int | None = None
    completed_years: list[str] = Field(default_factory=list)
    computing_years: list[str] = Field(default_factory=list)
    queued_years: list[str] = Field(default_factory=list)
    message: str | None = None
    error: str | None = None
    cache_status: str | None = None
    # Set when the request was refused for an unreadable stored policy; the
    # route answers 422 (see EconomicImpactResult).
    unreadable_policies: UnreadablePolicies | None = None

    model_config = {"frozen": True}

    def to_dict(self) -> dict[str, Any]:
        """Return the response body, without the internal fields.

        ``cache_status`` and ``unreadable_policies`` are left out.
        """
        return {
            "status": self.status.value,
            "data": self.data,
            "progress": self.progress,
            "completed_years": self.completed_years,
            "computing_years": self.computing_years,
            "queued_years": self.queued_years,
            "message": self.message,
            "error": self.error,
        }

    @classmethod
    def completed(
        cls, data: dict, *, cache_status: str | None = None
    ) -> "BudgetWindowEconomicImpactResult":
        """Build a finished result with progress at 100."""
        return cls(
            status=ImpactStatus.OK,
            data=data,
            progress=100,
            cache_status=cache_status,
        )

    @classmethod
    def computing(
        cls,
        *,
        progress: int,
        years: BudgetWindowYearProgress,
        message: str,
        cache_status: str | None = None,
    ) -> "BudgetWindowEconomicImpactResult":
        """Build an in-progress result listing the done, running and queued years."""
        return cls(
            status=ImpactStatus.COMPUTING,
            data=None,
            progress=progress,
            completed_years=years.completed_years,
            computing_years=years.computing_years,
            queued_years=years.queued_years,
            message=message,
            cache_status=cache_status,
        )

    @classmethod
    def failed(
        cls,
        message: str,
        *,
        completed_years: list[str] | None = None,
        computing_years: list[str] | None = None,
        queued_years: list[str] | None = None,
        cache_status: str | None = None,
    ) -> "BudgetWindowEconomicImpactResult":
        """Build an error result, copying the message into ``error`` and logging it."""
        logger.log_struct({"message": message}, severity="ERROR")
        return cls(
            status=ImpactStatus.ERROR,
            data=None,
            completed_years=completed_years or [],
            computing_years=computing_years or [],
            queued_years=queued_years or [],
            message=message,
            error=message,
            cache_status=cache_status,
        )

    @classmethod
    def refused_for_unreadable_policies(
        cls, unreadable_policies: UnreadablePolicies
    ) -> "BudgetWindowEconomicImpactResult":
        """Refuse a request whose stored policies simulations can't read.

        Logged at WARNING, not ERROR: the route answers 422, a client error.
        """
        _log_unreadable_policies(unreadable_policies)
        return cls(
            status=ImpactStatus.ERROR,
            message=unreadable_policies.message,
            error=unreadable_policies.message,
            unreadable_policies=unreadable_policies,
        )
