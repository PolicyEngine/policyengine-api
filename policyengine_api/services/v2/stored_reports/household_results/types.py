"""The result of a household report: each simulation's calculated household.

A household report's simulations each calculate the report's stored
household under one policy. Each side's run calculates the variables its
report's request listed, which ``household_run_variables`` records, or
every variable, with no row there. The household function stores each simulation
run's calculation in ``simulation_runs.household_result``, as the same
result document a household calculation stores in ``household_jobs.result``
(``household_calculations.types.StoredExecutionResult``), or, for a
calculation the household function refused, its failure document
(``StoredExecutionFailure``). Once the report's run has succeeded, the result
is both calculations, read from those documents; once it has failed, each
side's failure, where its document records one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from uuid import UUID

    from pydantic import JsonValue

    from policyengine_api.services.v2.household_calculations.types import (
        HouseholdCalculationOutput,
    )


class HouseholdResultUnreadableError(RuntimeError):
    """A succeeded household report run's calculated households cannot be read.

    A simulation run it names is missing, or holds no result document of the
    household contract's version 1 with a calculated household.
    """


@dataclass(frozen=True)
class HouseholdResultRows:
    """The result documents of a report run's simulation runs, by run ID.

    A run with no stored document maps to None; a run that does not exist is
    absent.
    """

    documents: dict[UUID, JsonValue]


@dataclass(frozen=True)
class HouseholdReportResult:
    """A household report's result: the baseline's and the reform's calculations.

    Each is the stored household with every value the calculation filled in,
    its warnings and its SPM settings and receipt. ``reform`` is None for a
    report of the baseline alone.
    """

    baseline: HouseholdCalculationOutput
    reform: HouseholdCalculationOutput | None


@dataclass(frozen=True)
class HouseholdReportSideFailure:
    """The household function's error for one side's calculation.

    It is read from the side's failure document, which always names its
    ``code``, such as ``invalid_inputs``; ``input_errors`` names each input
    the country model does not recognize, and ``spm_error`` is an SPM error.
    """

    code: str
    message: str
    input_errors: tuple[dict[str, JsonValue], ...]
    spm_error: dict[str, JsonValue] | None


@dataclass(frozen=True)
class CalculatedVariables:
    """The variables each side's simulation run calculated, sorted.

    A side is None when its run calculated every variable: one created before
    requests could list variables, or by a request that listed none.
    ``reform`` is also None for a report of the baseline alone.
    """

    baseline: tuple[str, ...] | None
    reform: tuple[str, ...] | None


@dataclass(frozen=True)
class HouseholdReportFailure:
    """Why each side of a failed household report run failed, where it says.

    Each is the household function's error for that side's calculation. A
    side is None when it succeeded, has no failure document (a
    run failed outside its calculation, such as one Modal refused, records
    none) or has one that cannot be read; the report run's error message
    still says why it failed. ``reform`` is also None for a report of the
    baseline alone.
    """

    baseline: HouseholdReportSideFailure | None
    reform: HouseholdReportSideFailure | None


@dataclass(frozen=True)
class HouseholdReportOutcome:
    """What a household report's run read gives beside the report's definition.

    ``result`` holds the calculated households once the run has succeeded,
    ``failure`` each side's failure once it has failed, and
    ``calculated_variables`` the variables each side's run calculates,
    whatever its status. All three are None for a report with no run.
    """

    result: HouseholdReportResult | None
    failure: HouseholdReportFailure | None
    calculated_variables: CalculatedVariables | None
