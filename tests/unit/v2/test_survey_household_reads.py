"""Read a stored report run's survey households, over SQLite and a stand-in bucket.

The simulation service stores the runs and their results, and its workers the
output files; here a test stores both.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import numpy as np
import pytest
from microdf import MicroDataFrame

from policyengine_api.data.v2.models import (
    Household,
    Region,
    ReportRunTrigger,
    SimulationRun,
    User,
    UserReportRunAssociation,
)
from policyengine_api.services.v2.identity.types import UnauthenticatedPrincipal
from policyengine_api.services.v2.stored_reports.database_session import (
    StoredReportDatabaseSession,
)
from policyengine_api.services.v2.stored_reports.output_files.types import (
    SimulationOutputColumnMissingError,
    SimulationOutputGoneError,
)
from policyengine_api.services.v2.stored_reports.services import V2StoredReportService
from policyengine_api.services.v2.stored_reports.survey_households.validators import (
    ReportRunNotSucceededError,
    SurveyHouseholdsNotAvailableError,
)
from policyengine_api.services.v2.stored_reports.validators import (
    BudgetWindowYearNotFoundError,
    NotABudgetWindowError,
    ReportRunNotFoundError,
    ReportStorageError,
    StoredReportNotFoundError,
)
from tests.fixtures.economy_results import RunIds, uk_economy_result, us_economy_result
from tests.integration.stored_report_rows import (
    STARTED_AT,
    BudgetWindowYear,
    CatalogRows,
    RunSettings,
    StoredReport,
    store_budget_window_run,
    store_catalog,
    store_report,
    store_report_run,
)
from tests.unit.v2.simulation_output_support import (
    FakeBucket,
    household_table,
    reform_household_table,
    simulation_output,
)
from tests.unit.v2.sqlite_report_rows import CURRENT_VERSIONS, sqlite_sessions
from tests.unit.v2.test_stored_resource_storage_failures import UnreachableDatabase

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Any

    import pandas as pd
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from policyengine_api.services.v2.stored_reports.survey_households.types import (
        SurveyHouseholdColumns,
    )

RUN = RunSettings(
    versions={
        "country_package_version": CURRENT_VERSIONS.country_package_version,
        "policyengine_version": CURRENT_VERSIONS.policyengine_version,
    }
)


@pytest.fixture
def sessions() -> Iterator[sessionmaker[Session]]:
    yield from sqlite_sessions()


@dataclass
class ReportStore:
    """Store reports, their runs and output files, and read their households."""

    sessions: sessionmaker[Session]
    bucket: FakeBucket = field(default_factory=FakeBucket)

    @property
    def service(self) -> V2StoredReportService:
        return V2StoredReportService(
            StoredReportDatabaseSession(self.sessions),
            current_versions=lambda country_id: CURRENT_VERSIONS,
            download_output_file=self.bucket.download,
        )

    def catalog(self, country: str = "us", *, region_code: str) -> CatalogRows:
        with self.sessions.begin() as session:
            catalog = store_catalog(session, country)
            region = session.get(Region, catalog.region_id)
            assert region is not None
            region.code = region_code
        return catalog

    def report(self, catalog: CatalogRows, **columns: Any) -> StoredReport:
        with self.sessions.begin() as session:
            return store_report(session, catalog, **columns)

    def run(
        self,
        catalog: CatalogRows,
        report: StoredReport,
        settings: RunSettings = RUN,
        result: dict[str, Any] | None = None,
    ) -> RunIds:
        with self.sessions.begin() as session:
            return store_report_run(session, catalog, report, settings, result)

    def files(
        self, run_ids: RunIds, baseline: pd.DataFrame, reform: pd.DataFrame
    ) -> None:
        """Keep the run's two output files, and record them as the workers do."""
        with self.sessions.begin() as session:
            for simulation_run_id, households in (
                (run_ids.baseline_simulation_run_id, baseline),
                (run_ids.reform_simulation_run_id, reform),
            ):
                output_file = self.bucket.store(
                    simulation_output(households), simulation_run_id=simulation_run_id
                )
                simulation_run = session.get(SimulationRun, simulation_run_id)
                assert simulation_run is not None
                simulation_run.output_uri = output_file.output_uri
                simulation_run.output_sha256 = output_file.output_sha256

    def user_who_asked_for(self, report_run_id: UUID) -> UnauthenticatedPrincipal:
        """Store a signed-out browser's user who asked for the run; return them."""
        with self.sessions.begin() as session:
            user = User(user_type="unauthenticated")
            session.add(user)
            session.flush()
            session.add(
                UserReportRunAssociation(
                    user_id=user.id,
                    report_run_id=report_run_id,
                    requested_at=STARTED_AT,
                    trigger=ReportRunTrigger.MANUAL,
                )
            )
            return UnauthenticatedPrincipal(user_id=user.id)


@pytest.fixture
def store(sessions: sessionmaker[Session]) -> ReportStore:
    return ReportStore(sessions)


def weighted_totals(households: pd.DataFrame) -> tuple[float, float]:
    """Return the weighted households and net income, as the workers total them."""
    weighted = MicroDataFrame(households, weights="household_weight")
    return (
        float(np.asarray(households["household_weight"], dtype=float).sum()),
        float(weighted["household_net_income"].sum()),
    )


def read_households_checked_against_report_totals(
    store: ReportStore,
    *,
    region_code: str,
    baseline: pd.DataFrame,
    reform: pd.DataFrame,
) -> SurveyHouseholdColumns:
    """Store a US report on the region whose run calculated these households.

    Read its survey households, check that they are its run's and that their
    weighted totals are its budget's, and return them.
    """
    household_total, baseline_net_income = weighted_totals(baseline)
    _, reform_net_income = weighted_totals(reform)
    result = us_economy_result()
    result["budget"]["households"] = household_total
    result["budget"]["baseline_net_income"] = baseline_net_income
    catalog = store.catalog(region_code=region_code)
    report = store.report(catalog)
    run_ids = store.run(catalog, report, result=result)
    store.files(run_ids, baseline, reform)

    read = store.service.get_survey_households(
        country_id="us", report_id=report.report_id
    )

    assert (read.report_id, read.run_id, read.year) == (
        report.report_id,
        run_ids.report_run_id,
        2026,
    )
    households = read.households
    weights = households.household_weight
    budget = store.service.get_report(
        country_id="us", report_id=report.report_id
    ).result.budget
    assert sum(weights) == pytest.approx(budget.households, rel=1e-9)
    assert sum(
        weight * net_income
        for weight, net_income in zip(
            weights, households.baseline_household_net_income, strict=True
        )
    ) == pytest.approx(budget.baseline_net_income, rel=1e-9)
    assert sum(
        weight * net_income
        for weight, net_income in zip(
            weights, households.reform_household_net_income, strict=True
        )
    ) == pytest.approx(reform_net_income, rel=1e-9)
    return households


def test_a_runs_households_add_up_to_its_reports_totals(store: ReportStore) -> None:
    read_households_checked_against_report_totals(
        store,
        region_code="us",
        baseline=household_table(),
        reform=reform_household_table(),
    )


def test_a_state_reports_households_add_up_to_its_reports_totals(
    store: ReportStore,
) -> None:
    # A state run calculates only its state's households: here Montana's,
    # in its two congressional districts.
    montana_districts = [3001, 3002, 3001, 3002, 3001, 3002]

    households = read_households_checked_against_report_totals(
        store,
        region_code="state/mt",
        baseline=household_table(congressional_district_geoid=montana_districts),
        reform=reform_household_table(congressional_district_geoid=montana_districts),
    )

    assert households.congressional_district_geoid == montana_districts


@pytest.mark.parametrize(
    ("country", "region_code"),
    [
        pytest.param("uk", "uk", id="the UK"),
        pytest.param("uk", "country/wales", id="a UK nation"),
        pytest.param("uk", "us", id="the UK, whatever its region"),
        pytest.param("uk", "state/ca", id="the UK, even on a US state's region"),
        pytest.param("us", "congressional_district/CA-01", id="a district"),
        pytest.param("us", "place/NJ-57000", id="a place"),
    ],
)
def test_other_reports_are_refused_before_any_file_is_read(
    store: ReportStore, country: str, region_code: str
) -> None:
    catalog = store.catalog(country, region_code=region_code)
    report = store.report(catalog)
    result = uk_economy_result() if country == "uk" else us_economy_result()
    run_ids = store.run(catalog, report, result=result)
    store.files(run_ids, household_table(), reform_household_table())

    with pytest.raises(SurveyHouseholdsNotAvailableError):
        store.service.get_survey_households(
            country_id=country, report_id=report.report_id
        )

    assert store.bucket.downloads == []


@pytest.mark.parametrize("region_code", ["us", "state/mt"])
def test_a_household_report_is_refused(store: ReportStore, region_code: str) -> None:
    catalog = store.catalog(region_code=region_code)
    household_id = uuid4()
    with store.sessions.begin() as session:
        session.add(
            Household(
                id=household_id,
                country_id="us",
                default_year=2026,
                household_data={"people": {"you": {"age": {"2026": 40}}}},
                canonicalization_version=1,
                content_hash=uuid4().hex * 2,
            )
        )
    report = store.report(catalog, household_id=household_id)
    store.run(catalog, report)

    with pytest.raises(SurveyHouseholdsNotAvailableError, match="household report"):
        store.service.get_survey_households(country_id="us", report_id=report.report_id)

    assert store.bucket.downloads == []


def test_a_budget_windows_year_gives_that_years_households(store: ReportStore) -> None:
    catalog = store.catalog(region_code="us")
    report = store.report(catalog, budget_window_size=2)
    newer = replace(
        RUN,
        created_at=STARTED_AT.replace(day=20),
        versions={**RUN.versions, "policyengine_version": "6.18.0"},
    )
    with store.sessions.begin() as session:
        window_run_id = store_budget_window_run(session, catalog, report, RUN)
        newer_window_run_id = store_budget_window_run(session, catalog, report, newer)
    year_runs = {
        year: store.run(
            catalog,
            report,
            replace(RUN, budget_window_year=BudgetWindowYear(window_run_id, year)),
        )
        for year in (2026, 2027)
    }
    store.run(
        catalog,
        report,
        replace(newer, budget_window_year=BudgetWindowYear(newer_window_run_id, 2027)),
    )
    for year, run_ids in year_runs.items():
        baseline = household_table(household_net_income=[float(year)] * 6)
        store.files(run_ids, baseline, reform_household_table())

    read = store.service.get_survey_households(
        country_id="us", report_id=report.report_id, run_id=window_run_id, year=2027
    )

    assert (read.run_id, read.year) == (year_runs[2027].report_run_id, 2027)
    assert read.households.baseline_household_net_income == [2027.0] * 6
    with pytest.raises(BudgetWindowYearNotFoundError):
        store.service.get_survey_households(
            country_id="us", report_id=report.report_id, year=2028
        )


def test_a_budget_window_read_without_a_year_is_refused(store: ReportStore) -> None:
    catalog = store.catalog(region_code="us")
    report = store.report(catalog, budget_window_size=2)

    with pytest.raises(SurveyHouseholdsNotAvailableError, match="year"):
        store.service.get_survey_households(country_id="us", report_id=report.report_id)


def test_a_year_of_an_economy_report_is_refused_as_its_read_is(
    store: ReportStore,
) -> None:
    catalog = store.catalog(region_code="us")
    report = store.report(catalog)

    with pytest.raises(NotABudgetWindowError):
        store.service.get_survey_households(
            country_id="us", report_id=report.report_id, year=2026
        )


@pytest.mark.parametrize("run_status", ["pending", "running", "failed"])
def test_a_run_that_has_not_succeeded_is_refused(
    store: ReportStore, run_status: str
) -> None:
    catalog = store.catalog(region_code="us")
    report = store.report(catalog)
    store.run(catalog, report, replace(RUN, status=run_status))

    with pytest.raises(ReportRunNotSucceededError, match=run_status):
        store.service.get_survey_households(country_id="us", report_id=report.report_id)

    assert store.bucket.downloads == []


def test_a_report_with_no_run_is_refused(store: ReportStore) -> None:
    catalog = store.catalog(region_code="us")
    report = store.report(catalog)

    with pytest.raises(ReportRunNotSucceededError, match="no run"):
        store.service.get_survey_households(country_id="us", report_id=report.report_id)


def test_the_run_named_is_read_in_place_of_the_default(store: ReportStore) -> None:
    catalog = store.catalog(region_code="us")
    report = store.report(catalog)
    older = store.run(
        catalog,
        report,
        replace(RUN, versions={**RUN.versions, "policyengine_version": "6.0.0"}),
    )
    newer = store.run(
        catalog, report, replace(RUN, created_at=STARTED_AT.replace(day=20))
    )
    store.files(older, household_table(), household_table())
    store.files(newer, household_table(), reform_household_table())

    def run_read(run_id: UUID | None) -> UUID:
        return store.service.get_survey_households(
            country_id="us", report_id=report.report_id, run_id=run_id
        ).run_id

    assert run_read(None) == newer.report_run_id
    assert run_read(older.report_run_id) == older.report_run_id
    with pytest.raises(ReportRunNotFoundError):
        run_read(uuid4())


def test_a_user_reads_the_run_they_asked_for_last(store: ReportStore) -> None:
    catalog = store.catalog(region_code="us")
    report = store.report(catalog)
    requested = store.run(
        catalog,
        report,
        replace(RUN, versions={**RUN.versions, "policyengine_version": "6.0.0"}),
    )
    default = store.run(
        catalog, report, replace(RUN, created_at=STARTED_AT.replace(day=20))
    )
    for run_ids in (requested, default):
        store.files(run_ids, household_table(), reform_household_table())
    requester = store.user_who_asked_for(requested.report_run_id)

    def run_read(requester: UnauthenticatedPrincipal | None) -> UUID:
        return store.service.get_survey_households(
            country_id="us", report_id=report.report_id, requester=requester
        ).run_id

    assert run_read(requester) == requested.report_run_id
    assert run_read(None) == default.report_run_id


def test_a_user_reads_a_year_of_the_window_run_they_asked_for_last(
    store: ReportStore,
) -> None:
    catalog = store.catalog(region_code="us")
    report = store.report(catalog, budget_window_size=2)
    year_runs = []
    for day in (15, 20):
        settings = replace(
            RUN,
            created_at=STARTED_AT.replace(day=day),
            versions={**RUN.versions, "policyengine_version": f"6.0.{day}"},
        )
        with store.sessions.begin() as session:
            window_run_id = store_budget_window_run(session, catalog, report, settings)
        window_year = BudgetWindowYear(window_run_id, 2027)
        run_ids = store.run(
            catalog, report, replace(settings, budget_window_year=window_year)
        )
        store.files(run_ids, household_table(), reform_household_table())
        year_runs.append(run_ids.report_run_id)
    requested_run_id, default_run_id = year_runs
    requester = store.user_who_asked_for(requested_run_id)

    def run_read(requester: UnauthenticatedPrincipal | None) -> UUID:
        return store.service.get_survey_households(
            country_id="us", report_id=report.report_id, year=2027, requester=requester
        ).run_id

    assert run_read(requester) == requested_run_id
    assert run_read(None) == default_run_id


def test_another_countrys_report_is_not_found(store: ReportStore) -> None:
    catalog = store.catalog("uk", region_code="uk")
    report = store.report(catalog)

    with pytest.raises(StoredReportNotFoundError):
        store.service.get_survey_households(country_id="us", report_id=report.report_id)


@pytest.mark.parametrize("recorded", [True, False], ids=["deleted", "not recorded"])
def test_a_run_whose_file_is_gone_is_refused(
    store: ReportStore,
    *,
    recorded: bool,
) -> None:
    catalog = store.catalog(region_code="us")
    report = store.report(catalog)
    run_ids = store.run(catalog, report)
    if recorded:
        store.files(run_ids, household_table(), reform_household_table())
        store.bucket.files.clear()

    with pytest.raises(SimulationOutputGoneError):
        store.service.get_survey_households(country_id="us", report_id=report.report_id)


def test_a_file_lacking_a_column_is_refused_naming_it(store: ReportStore) -> None:
    catalog = store.catalog(region_code="us")
    report = store.report(catalog)
    run_ids = store.run(catalog, report)
    older_baseline = household_table().drop(columns="congressional_district_geoid")
    store.files(run_ids, older_baseline, reform_household_table())

    with pytest.raises(
        SimulationOutputColumnMissingError, match="congressional_district_geoid"
    ):
        store.service.get_survey_households(country_id="us", report_id=report.report_id)


class WatchedDatabaseSession(StoredReportDatabaseSession):
    """The service's database session, saying whether one is open."""

    is_open = False

    @contextmanager
    def read(self) -> Iterator[Session]:
        with super().read() as session:
            self.is_open = True
            try:
                yield session
            finally:
                self.is_open = False


def test_files_are_downloaded_once_the_database_session_is_closed(
    store: ReportStore,
) -> None:
    catalog = store.catalog(region_code="us")
    report = store.report(catalog)
    run_ids = store.run(catalog, report)
    store.files(run_ids, household_table(), reform_household_table())
    database_session = WatchedDatabaseSession(store.sessions)
    open_during_downloads: list[bool] = []

    def download(output_uri: str) -> bytes:
        open_during_downloads.append(database_session.is_open)
        return store.bucket.download(output_uri)

    V2StoredReportService(
        database_session,
        current_versions=lambda country_id: CURRENT_VERSIONS,
        download_output_file=download,
    ).get_survey_households(country_id="us", report_id=report.report_id)

    assert open_during_downloads == [False, False]


def test_an_unreachable_database_is_a_storage_failure() -> None:
    service = V2StoredReportService(
        UnreachableDatabase(), current_versions=lambda country_id: CURRENT_VERSIONS
    )

    with pytest.raises(ReportStorageError):
        service.get_survey_households(country_id="us", report_id=uuid4())
