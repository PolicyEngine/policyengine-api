"""Shared setup and reads for the catalog publication integration tests.

``emptied_catalog`` brings the disposable v2 database to the Alembic head and
empties its catalog before and after a test. ``row_counts`` and
``stored_identifiers`` read tables through their mapped classes, so a test can
check that a publication added, kept or removed exactly the rows it should.
``save_calculation_rows`` stores what people save: a simulation and a report
with a run each, and a dataset version. ``clear_format_2_fields`` makes stored
versions look as if published before catalog format 2.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from alembic import command
from alembic.config import Config
from sqlalchemy import func, null, select, update
from sqlmodel import col

from policyengine_api.data.v2.models import (
    Dataset,
    DatasetVersion,
    DynamicParameter,
    Parameter,
    ParameterNode,
    ParameterValue,
    Region,
    Report,
    ReportRun,
    Simulation,
    SimulationRun,
    TaxBenefitModel,
    TaxBenefitModelVersion,
    Variable,
)
from tests.fixtures.database_sessions import truncate

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from uuid import UUID

    from sqlalchemy import ColumnElement, Update
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

REPO = Path(__file__).parents[2]
# The catalog tables publication writes, by name, with their mapped classes.
CATALOG_MODELS: dict[str, Any] = {
    "tax_benefit_models": TaxBenefitModel,
    "tax_benefit_model_versions": TaxBenefitModelVersion,
    "variables": Variable,
    "parameter_nodes": ParameterNode,
    "parameters": Parameter,
    "parameter_values": ParameterValue,
    "datasets": Dataset,
    "regions": Region,
}


@contextmanager
def emptied_catalog(
    sessions: sessionmaker[Session],
) -> Iterator[sessionmaker[Session]]:
    """Yield ``sessions`` on a v2 database at the Alembic head with no catalog.

    The catalog is emptied again on exit. Policies and dynamics name a model, so
    the truncation removes them too, with every row that names a catalog row.
    """
    command.upgrade(Config(str(REPO / "alembic-v2.ini")), "head")
    with sessions.begin() as session:
        truncate(session, TaxBenefitModel)
    try:
        yield sessions
    finally:
        with sessions.begin() as session:
            truncate(session, TaxBenefitModel)


def row_counts(
    sessions: sessionmaker[Session], models: Mapping[str, Any]
) -> dict[str, int]:
    """Return the number of rows of each table, by the name ``models`` gives it."""
    with sessions() as session:
        return {
            table_name: session.execute(
                select(func.count()).select_from(model)
            ).scalar_one()
            for table_name, model in models.items()
        }


def stored_identifiers(
    sessions: sessionmaker[Session], models: Mapping[str, Any] = CATALOG_MODELS
) -> dict[str, tuple[str, ...]]:
    """Return every row ID of each table, in order, by the name ``models`` gives it."""
    with sessions() as session:
        return {
            table_name: tuple(
                str(row_id)
                for row_id in session.scalars(
                    select(col(model.id)).order_by(col(model.id))
                )
            )
            for table_name, model in models.items()
        }


@dataclass(frozen=True)
class SavedCalculationRows:
    """The IDs of the rows ``save_calculation_rows`` stored.

    ``input_dataset_id`` is the published dataset that the simulation and the
    report name, and ``output_dataset_id`` the generated one that the dataset
    version names.
    """

    simulation_id: UUID
    simulation_run_id: UUID
    report_id: UUID
    report_run_id: UUID
    dataset_version_id: UUID
    input_dataset_id: UUID
    output_dataset_id: UUID


def save_calculation_rows(sessions: sessionmaker[Session]) -> SavedCalculationRows:
    """Store a US simulation and report, a run of each, and a dataset version.

    They are committed in a transaction of their own, and name rows of the
    published US catalog, of which one version must be stored.
    """
    with sessions() as session:
        model = session.scalars(
            select(TaxBenefitModel).where(
                col(TaxBenefitModel.name) == "policyengine-us"
            )
        ).one()
        model_version = session.scalars(
            select(TaxBenefitModelVersion).where(
                col(TaxBenefitModelVersion.model_id) == model.id
            )
        ).one()
        input_dataset = session.scalars(
            select(Dataset).where(
                col(Dataset.tax_benefit_model_version_id) == model_version.id,
                col(Dataset.name) == "populace_us_2024",
            )
        ).one()
        region = session.scalars(
            select(Region).where(
                col(Region.tax_benefit_model_version_id) == model_version.id,
                col(Region.code) == "us",
            )
        ).one()
        output_dataset = Dataset(
            name="existing-run-output",
            description="Existing generated output",
            storage_path="private-output-reference",
            year=2025,
            is_output_dataset=True,
            tax_benefit_model_version_id=model_version.id,
        )
        session.add(output_dataset)
        session.flush()
        dataset_version = DatasetVersion(
            name="existing-user-version",
            description="Existing independently versioned data",
            dataset_id=output_dataset.id,
            tax_benefit_model_id=model.id,
        )
        simulation = Simulation(
            dataset_id=input_dataset.id,
            tax_benefit_model_version_id=model_version.id,
            region_id=region.id,
        )
        report = Report(
            country="us",
            type="economy",
            tax_benefit_model_id=model.id,
            dataset_id=input_dataset.id,
            region_id=region.id,
        )
        session.add_all((dataset_version, simulation, report))
        session.flush()
        simulation_run = SimulationRun(
            simulation_id=simulation.id,
            year=2025,
            tax_benefit_model_version_id=model_version.id,
            country_package_version="existing-country-version",
            policyengine_version="existing-policyengine-version",
        )
        session.add(simulation_run)
        session.flush()
        report_run = ReportRun(
            report_id=report.id,
            baseline_simulation_run_id=simulation_run.id,
            country_package_version="existing-country-version",
            policyengine_version="existing-policyengine-version",
        )
        session.add(report_run)
        session.commit()
        return SavedCalculationRows(
            simulation_id=simulation.id,
            simulation_run_id=simulation_run.id,
            report_id=report.id,
            report_run_id=report_run.id,
            dataset_version_id=dataset_version.id,
            input_dataset_id=input_dataset.id,
            output_dataset_id=output_dataset.id,
        )


def clear_version_format_2_fields(*conditions: ColumnElement[bool]) -> Update:
    """Build an UPDATE of the versions that meet ``conditions``, or of every one.

    It clears their catalog format 2 fields, so they look as if published
    before format 2. The JSON columns get SQL NULL (``null()``), not JSON's
    null.
    """
    return (
        update(TaxBenefitModelVersion)
        .where(*conditions)
        .values(catalog_format=None, entities=null(), basic_inputs=null())
    )


def clear_format_2_fields(session: Session) -> None:
    """Make every stored version look as if published before catalog format 2.

    Clears the versions' format 2 fields, and those of their variables,
    parameters and dynamic parameters, in the Session's transaction.
    """
    session.execute(clear_version_format_2_fields())
    session.execute(
        update(Variable).values(
            is_input_variable=None,
            hidden_input=None,
            module_name=None,
            adds_parameter_path=None,
            subtracts_parameter_path=None,
            enum_values=null(),
            unit=None,
            definition_period=None,
        )
    )
    session.execute(update(Parameter).values(economy=None, household=None))
    session.execute(update(DynamicParameter).values(economy=None, household=None))
