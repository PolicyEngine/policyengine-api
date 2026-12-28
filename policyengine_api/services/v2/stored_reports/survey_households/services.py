"""Read a US nationwide report run's survey households from its two output files."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from policyengine_api.services.v2.stored_reports.output_files.types import (
        SimulationOutputFile,
    )
    from policyengine_api.services.v2.stored_reports.survey_households.types import (
        SurveyHouseholdColumns,
    )


def survey_household_columns(
    baseline_file: SimulationOutputFile,
    reform_file: SimulationOutputFile,
    *,
    download: Callable[[str], bytes],
) -> SurveyHouseholdColumns:
    """Return the households of a report run's two output files, as lists."""
    raise NotImplementedError
