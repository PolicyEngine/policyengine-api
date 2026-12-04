"""Read which v2 reports are local-area reports, from their catalog rows.

The tables are SQLite's copy of the v2 schema. A report created with
``data_source: "local_area_dataset"`` is stored as an ordinary report on the
dataset the catalog version gives local areas, and nothing stores the
request's field. So a UK-wide or nation report is a local-area report when
its dataset is the default dataset of both the constituency and the
local-authority regions, and a US nationwide report when it is the default
dataset of both the state and the congressional-district regions, as the
simulation service decides it. Neither is when the national region uses that
dataset too: such a release gives local areas no dataset of their own.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest

from policyengine_api.data.v2.models import (
    Dataset,
    Region,
    RegionType,
    TaxBenefitModel,
    TaxBenefitModelVersion,
)
from tests.unit.v2.sqlite_report_rows import (
    ReportPlace,
    ReportToStore,
    report_service,
    sqlite_sessions,
    store_economy_report,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from policyengine_api.services.v2.stored_reports.services import (
        V2StoredReportService,
    )

DATASET_INDEPENDENT_KEY = "bcabc98b4e0d3eff" * 4
# The datasets .py's bundles give each country's national region and, from
# .py 6.10.0, its local areas.
NATIONAL_DATASETS = {"uk": "microcosm_uk_2024_25", "us": "populace_us_2024"}
LOCAL_AREA_DATASETS = {
    "uk": "microcosm_uk_2024_25_dense",
    "us": "populace_us_2024_acs_local",
}


@pytest.fixture
def sessions() -> Iterator[sessionmaker[Session]]:
    yield from sqlite_sessions()


@pytest.fixture
def reports(sessions: sessionmaker[Session]) -> V2StoredReportService:
    return report_service(sessions)


@dataclass(frozen=True)
class Catalog:
    """A catalog version of one country's model: its datasets and regions by code."""

    country: str
    model_id: UUID
    version_id: UUID
    datasets: dict[str, UUID]
    regions: dict[str, UUID]


def store_catalog(
    session: Session, country: str, region_rows: list[tuple[str, RegionType, str]]
) -> Catalog:
    """Store a catalog version of the country's model with the regions given.

    Each region row is its code, its type and the name of its default
    dataset; the version gets one dataset per name.
    """
    model = TaxBenefitModel(name=f"policyengine-{country}")
    version = TaxBenefitModelVersion(
        model=model,
        version=f"local-areas-{uuid4().hex[:8]}",
        current_law_id=1,
        metadata_time_periods=[2026],
    )
    session.add_all([model, version])
    session.flush()
    datasets = {
        name: Dataset(name=name, year=2026, tax_benefit_model_version_id=version.id)
        for name in {dataset_name for *_, dataset_name in region_rows}
    }
    session.add_all(datasets.values())
    session.flush()
    regions = {
        code: Region(
            code=code,
            label=code,
            region_type=region_type,
            tax_benefit_model_version_id=version.id,
            default_dataset_id=datasets[dataset_name].id,
        )
        for code, region_type, dataset_name in region_rows
    }
    session.add_all(regions.values())
    session.commit()
    return Catalog(
        country=country,
        model_id=model.id,
        version_id=version.id,
        datasets={name: dataset.id for name, dataset in datasets.items()},
        regions={code: region.id for code, region in regions.items()},
    )


def store_uk_catalog(
    session: Session,
    *,
    constituency_dataset: str = LOCAL_AREA_DATASETS["uk"],
    local_authority_dataset: str = LOCAL_AREA_DATASETS["uk"],
) -> Catalog:
    """Store a UK catalog version as .py 6.17.1's bundle describes it.

    UK-wide and the nations use the national dataset; constituencies and
    local authorities the datasets named, the local-area dataset unless a
    test names another.
    """
    return store_catalog(
        session,
        "uk",
        [
            ("uk", RegionType.NATIONAL, NATIONAL_DATASETS["uk"]),
            ("country/wales", RegionType.COUNTRY, NATIONAL_DATASETS["uk"]),
            ("constituency/W07000081", RegionType.CONSTITUENCY, constituency_dataset),
            (
                "local_authority/W06000015",
                RegionType.LOCAL_AUTHORITY,
                local_authority_dataset,
            ),
        ],
    )


def store_us_catalog(
    session: Session,
    *,
    state_dataset: str = LOCAL_AREA_DATASETS["us"],
    district_dataset: str = LOCAL_AREA_DATASETS["us"],
) -> Catalog:
    """Store a US catalog version as .py 6.22.2's bundle describes it.

    The nationwide region uses the national dataset; states and
    congressional districts the datasets named, the local-area dataset
    unless a test names another.
    """
    return store_catalog(
        session,
        "us",
        [
            ("us", RegionType.NATIONAL, NATIONAL_DATASETS["us"]),
            ("state/ca", RegionType.STATE, state_dataset),
            (
                "congressional_district/CA-01",
                RegionType.CONGRESSIONAL_DISTRICT,
                district_dataset,
            ),
        ],
    )


def store_country_catalog(session: Session, country: str) -> Catalog:
    """Store the country's catalog version as its bundle describes it."""
    return store_uk_catalog(session) if country == "uk" else store_us_catalog(session)


def store_report(
    session: Session, catalog: Catalog, *, region_code: str, dataset_name: str
) -> UUID:
    """Store an economy report of current law on the region and dataset named."""
    return store_economy_report(
        session,
        ReportPlace(
            country=catalog.country,
            model_id=catalog.model_id,
            version_id=catalog.version_id,
            dataset_id=catalog.datasets[dataset_name],
            region_id=catalog.regions[region_code],
        ),
        ReportToStore(dataset_independent_key=DATASET_INDEPENDENT_KEY),
    )


@pytest.mark.parametrize(
    ("country", "region_code"),
    [("uk", "uk"), ("uk", "country/wales"), ("us", "us")],
    ids=["uk", "nation", "us"],
)
def test_a_national_or_nation_report_on_the_local_area_dataset_is_a_local_area_report(
    sessions: sessionmaker[Session],
    reports: V2StoredReportService,
    country: str,
    region_code: str,
) -> None:
    with sessions() as session:
        report_id = store_report(
            session,
            store_country_catalog(session, country),
            region_code=region_code,
            dataset_name=LOCAL_AREA_DATASETS[country],
        )

    read = reports.get_report(country_id=country, report_id=report_id)
    (listed,) = reports.list_reports(country_id=country, report_ids=[report_id])
    (found,) = reports.search_reports(
        country_id=country, dataset_independent_key=DATASET_INDEPENDENT_KEY
    )

    assert read.data_source == "local_area_dataset"
    assert read.dataset_name == LOCAL_AREA_DATASETS[country]
    assert listed.data_source == "local_area_dataset"
    assert found.data_source == "local_area_dataset"


@pytest.mark.parametrize(
    ("country", "region_code"),
    [("uk", "uk"), ("uk", "country/wales"), ("us", "us")],
    ids=["uk", "nation", "us"],
)
def test_a_report_on_its_regions_own_dataset_is_not_a_local_area_report(
    sessions: sessionmaker[Session],
    reports: V2StoredReportService,
    country: str,
    region_code: str,
) -> None:
    with sessions() as session:
        report_id = store_report(
            session,
            store_country_catalog(session, country),
            region_code=region_code,
            dataset_name=NATIONAL_DATASETS[country],
        )

    read = reports.get_report(country_id=country, report_id=report_id)

    assert read.data_source is None


@pytest.mark.parametrize(
    ("country", "region_code"),
    [
        ("uk", "constituency/W07000081"),
        ("us", "state/ca"),
        ("us", "congressional_district/CA-01"),
    ],
    ids=["constituency", "state", "district"],
)
def test_a_local_area_regions_own_report_is_not_a_local_area_report(
    sessions: sessionmaker[Session],
    reports: V2StoredReportService,
    country: str,
    region_code: str,
) -> None:
    # A constituency's, state's or district's own report runs on the
    # local-area dataset filtered to that area: a state's calculates only its
    # own districts, and the others no other area.
    with sessions() as session:
        report_id = store_report(
            session,
            store_country_catalog(session, country),
            region_code=region_code,
            dataset_name=LOCAL_AREA_DATASETS[country],
        )

    read = reports.get_report(country_id=country, report_id=report_id)

    assert read.data_source is None


@pytest.mark.parametrize("country", ["uk", "us"])
def test_a_dataset_only_one_level_of_area_uses_is_not_the_local_area_dataset(
    sessions: sessionmaker[Session], reports: V2StoredReportService, country: str
) -> None:
    # A release whose two area levels name different datasets doesn't route
    # areas to their own dataset, so it has no local-area dataset.
    with sessions() as session:
        catalog = (
            store_uk_catalog(session, local_authority_dataset="microcosm_uk_la_only")
            if country == "uk"
            else store_us_catalog(session, district_dataset="populace_us_districts")
        )
        report_id = store_report(
            session,
            catalog,
            region_code=country,
            dataset_name=LOCAL_AREA_DATASETS[country],
        )

    read = reports.get_report(country_id=country, report_id=report_id)

    assert read.data_source is None


@pytest.mark.parametrize("country", ["uk", "us"])
def test_a_report_on_the_dataset_its_national_region_shares_with_areas_is_not_one(
    sessions: sessionmaker[Session], reports: V2StoredReportService, country: str
) -> None:
    # .py 6.5.0 gives US states and congressional districts the national
    # dataset, and 6.2.1 names them none, so the catalog gives them the
    # default dataset: such a release has no local-area dataset, and a
    # national report on its national dataset is an ordinary one.
    national_dataset = NATIONAL_DATASETS[country]
    with sessions() as session:
        catalog = (
            store_uk_catalog(
                session,
                constituency_dataset=national_dataset,
                local_authority_dataset=national_dataset,
            )
            if country == "uk"
            else store_us_catalog(
                session,
                state_dataset=national_dataset,
                district_dataset=national_dataset,
            )
        )
        report_id = store_report(
            session, catalog, region_code=country, dataset_name=national_dataset
        )

    read = reports.get_report(country_id=country, report_id=report_id)

    assert read.data_source is None
