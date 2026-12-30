"""Read a US nationwide or state report run's survey households from its output files.

The files are the ones the workers totalled the report from, so the
households' weighted totals are the report's. ``survey_household_source``
finds the run and its files in the database, and
``read_survey_households`` downloads and reads them, which needs no session.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.services.v2.stored_reports.database_connectors.reads_output_files import (  # noqa: E501  # a module path can't be split across lines
    read_output_files,
)
from policyengine_api.services.v2.stored_reports.output_files.services import (
    read_simulation_output,
)
from policyengine_api.services.v2.stored_reports.run_lookup.services import (
    as_seen_with_run,
    as_seen_with_window_year_run,
    stored_report,
)
from policyengine_api.services.v2.stored_reports.survey_households.transformations import (  # noqa: E501  # a module path can't be split across lines
    with_income_deciles,
)
from policyengine_api.services.v2.stored_reports.survey_households.types import (
    SurveyHouseholdSource,
    SurveyHouseholdsRead,
)
from policyengine_api.services.v2.stored_reports.survey_households.validators import (
    require_household_columns,
    require_same_households,
    require_succeeded_run,
    require_survey_households_report,
)
from policyengine_api.services.v2.stored_reports.validators import require_reform_run

if TYPE_CHECKING:
    from collections.abc import Callable
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.services.v2.identity.types import AccountPrincipal
    from policyengine_api.services.v2.stored_reports.output_files.types import (
        SimulationOutputFile,
    )
    from policyengine_api.services.v2.stored_reports.survey_households.types import (
        SurveyHouseholdColumns,
    )

HOUSEHOLD_ENTITY = "household"


def survey_household_source(  # noqa: PLR0913  # the session, then what names the report and its run
    session: Session,
    *,
    country_id: str,
    report_id: UUID,
    run_id: UUID | None,
    year: int | None,
    requester: AccountPrincipal | None,
) -> SurveyHouseholdSource:
    """Return the report run whose households are read, and its two files.

    The run is the one a read of the report answers, or of a budget window's
    ``year``. Raise SurveyHouseholdsNotAvailableError for a report whose
    households aren't given, before its run is looked up,
    ReportRunNotSucceededError for a run that hasn't succeeded, and the
    errors of finding the report and its run.
    """
    stored = stored_report(session, country_id=country_id, report_id=report_id)
    require_survey_households_report(stored, year=year)
    if year is None:
        stored = as_seen_with_run(session, stored, run_id=run_id, requester=requester)
    else:
        stored = as_seen_with_window_year_run(
            session, stored, year=year, run_id=run_id, requester=requester
        )
    run = require_succeeded_run(stored)
    baseline_run_id = run.baseline_simulation_run_id
    reform_run_id = require_reform_run(run)
    output_files = read_output_files(
        session, simulation_run_ids=(baseline_run_id, reform_run_id)
    )
    return SurveyHouseholdSource(
        report_id=report_id,
        run_id=run.id,
        year=stored.report.year if year is None else year,
        baseline_file=output_files[baseline_run_id],
        reform_file=output_files[reform_run_id],
    )


def survey_household_columns(
    baseline_file: SimulationOutputFile,
    reform_file: SimulationOutputFile,
    *,
    download: Callable[[str], bytes],
) -> SurveyHouseholdColumns:
    """Return the households of a report run's two output files, as lists.

    Values are as stored, without rounding, except the income tenths, which
    are ranked over all the households (``with_income_deciles``). Raise
    ``read_simulation_output``'s errors, and SimulationOutputUnreadableError
    when the files don't list the same households in the same order or a
    household lacks a number.
    """
    baseline = read_simulation_output(
        baseline_file,
        entity=HOUSEHOLD_ENTITY,
        columns=(
            "household_id",
            "household_weight",
            "household_count_people",
            "congressional_district_geoid",
            "household_net_income",
        ),
        download=download,
    )
    reform = read_simulation_output(
        reform_file,
        entity=HOUSEHOLD_ENTITY,
        columns=("household_id", "household_net_income"),
        download=download,
    )
    require_same_households(baseline["household_id"], reform["household_id"])
    return with_income_deciles(
        require_household_columns(
            {
                "household_weight": baseline["household_weight"],
                "household_count_people": baseline["household_count_people"],
                "congressional_district_geoid": baseline[
                    "congressional_district_geoid"
                ],
                "baseline_household_net_income": baseline["household_net_income"],
                "reform_household_net_income": reform["household_net_income"],
            }
        )
    )


def read_survey_households(
    source: SurveyHouseholdSource, *, download: Callable[[str], bytes]
) -> SurveyHouseholdsRead:
    """Return the report run's survey households, read from its two files.

    Raise ``survey_household_columns``'s errors.
    """
    return SurveyHouseholdsRead(
        report_id=source.report_id,
        run_id=source.run_id,
        year=source.year,
        households=survey_household_columns(
            source.baseline_file, source.reform_file, download=download
        ),
    )
