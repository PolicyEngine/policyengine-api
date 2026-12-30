"""Rows and clients of the integration tests of stored policies' old paths.

API v1's rows are in MySQL and API v2's in PostgreSQL. The UK catalog holds
some parameters under both names, the old one and the current one, as the
catalog of policyengine-uk 3.0.1 holds the National Insurance rates.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from flask import Flask
from sqlalchemy import delete, select
from sqlmodel import col

from policyengine_api.asgi_factory import create_asgi_app
from policyengine_api.data.v1_models import Policy as V1Policy
from policyengine_api.data.v1_models import ReportOutput as V1ReportOutput
from policyengine_api.data.v1_models import Simulation as V1Simulation
from policyengine_api.data.v1_models import UserPolicy as V1UserPolicy
from policyengine_api.data.v2.models import (
    Dataset,
    Dynamic,
    DynamicParameter,
    DynamicParameterValue,
    HouseholdJob,
    LegacyPolicyMapping,
    LegacyUserPolicyMapping,
    Parameter,
    ParameterValue,
    Policy,
    Region,
    Report,
    Simulation,
    TaxBenefitModel,
    TaxBenefitModelVersion,
    User,
    UserPolicy,
)
from policyengine_api.dynamic_parameters import is_dynamic_parameter
from policyengine_api.fastapi_routes.dependencies import NativeRouteDependencies
from policyengine_api.migration_flags import (
    RouteImplementation,
    RouteImplementationSettings,
)
from policyengine_api.routes import policy_routes
from policyengine_api.services.policy_service import PolicyService
from policyengine_api.services.v2.dynamics.database_session import (
    DynamicDatabaseSession,
)
from policyengine_api.services.v2.dynamics.services import V2DynamicService
from policyengine_api.services.v2.policies.database_session import (
    PolicyDatabaseSession,
)
from policyengine_api.services.v2.policies.services import V2PolicyService
from tests.integration.simulation_rows import add_row

if TYPE_CHECKING:
    from collections.abc import Iterator

    import pytest
    from sqlalchemy.orm import Session as OrmSession
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

RUNNING_VERSION = "6.25.2"
NATIONAL_INSURANCE = "gov.hmrc.national_insurance"
OLD_MAIN_RATE = f"{NATIONAL_INSURANCE}.class_1.rates.employee.main"
MAIN_RATE = f"{NATIONAL_INSURANCE}.class_1.employee_scale[1].rate"
OLD_ADDITIONAL_RATE = f"{NATIONAL_INSURANCE}.class_1.rates.employee.additional"
ADDITIONAL_RATE = f"{NATIONAL_INSURANCE}.class_1.employee_scale[2].rate"
OLD_INCOME_ELASTICITY = "gov.simulation.labor_supply_responses.income_elasticity"
INCOME_ELASTICITY = "gov.simulation.labour_supply_responses.income_elasticity"
PERSONAL_ALLOWANCE = "gov.hmrc.income_tax.allowances.personal_allowance.amount"
UK_PARAMETERS = (
    OLD_MAIN_RATE,
    MAIN_RATE,
    OLD_ADDITIONAL_RATE,
    ADDITIONAL_RATE,
    OLD_INCOME_ELASTICITY,
    INCOME_ELASTICITY,
    PERSONAL_ALLOWANCE,
)
FIRST_PERIOD = "2026-01-01.2026-12-31"
SECOND_PERIOD = "2027-01-01.2100-12-31"


@dataclass(frozen=True)
class StoredCatalog:
    """The UK catalog version the tests run on, and its parameters' IDs by name."""

    model_id: UUID
    version_id: UUID
    parameter_ids: dict[str, UUID]


def _store_uk_catalog(session: Session) -> StoredCatalog:
    catalog = StoredCatalog(
        model_id=uuid4(),
        version_id=uuid4(),
        parameter_ids={name: uuid4() for name in UK_PARAMETERS},
    )
    add_row(session, TaxBenefitModel, id=catalog.model_id, name="policyengine-uk")
    add_row(
        session,
        TaxBenefitModelVersion,
        id=catalog.version_id,
        model_id=catalog.model_id,
        version=RUNNING_VERSION,
        current_law_id=1,
        metadata_time_periods=[2026],
    )
    for name, parameter_id in catalog.parameter_ids.items():
        add_row(
            session,
            DynamicParameter if is_dynamic_parameter("uk", name) else Parameter,
            id=parameter_id,
            name=name,
            tax_benefit_model_version_id=catalog.version_id,
        )
    return catalog


def _remove_v2_rows(session: Session, catalog: StoredCatalog) -> None:
    """Delete the model, each catalog version of it, and every UK row naming them.

    A test may publish another catalog version of the model, as when API v1
    moves to a later .py version.
    """
    policies = select(Policy.id).where(
        col(Policy.tax_benefit_model_id) == catalog.model_id
    )
    dynamics = select(Dynamic.id).where(
        col(Dynamic.tax_benefit_model_id) == catalog.model_id
    )
    version_ids = select(TaxBenefitModelVersion.id).where(
        col(TaxBenefitModelVersion.model_id) == catalog.model_id
    )
    for model, condition in (
        (LegacyUserPolicyMapping, col(LegacyUserPolicyMapping.country_id) == "uk"),
        (UserPolicy, col(UserPolicy.country_id) == "uk"),
        (User, col(User.primary_country) == "uk"),
        (LegacyPolicyMapping, col(LegacyPolicyMapping.country_id) == "uk"),
        (Report, col(Report.tax_benefit_model_id) == catalog.model_id),
        (
            HouseholdJob,
            col(HouseholdJob.tax_benefit_model_version_id).in_(version_ids),
        ),
        (Simulation, col(Simulation.tax_benefit_model_version_id).in_(version_ids)),
        (Region, col(Region.tax_benefit_model_version_id).in_(version_ids)),
        (Dataset, col(Dataset.tax_benefit_model_version_id).in_(version_ids)),
        (ParameterValue, col(ParameterValue.policy_id).in_(policies)),
        (DynamicParameterValue, col(DynamicParameterValue.dynamic_id).in_(dynamics)),
        (Dynamic, col(Dynamic.tax_benefit_model_id) == catalog.model_id),
        (Policy, col(Policy.tax_benefit_model_id) == catalog.model_id),
        (Parameter, col(Parameter.tax_benefit_model_version_id).in_(version_ids)),
        (
            DynamicParameter,
            col(DynamicParameter.tax_benefit_model_version_id).in_(version_ids),
        ),
        (
            TaxBenefitModelVersion,
            col(TaxBenefitModelVersion.model_id) == catalog.model_id,
        ),
        (TaxBenefitModel, col(TaxBenefitModel.id) == catalog.model_id),
    ):
        session.execute(delete(model).where(condition))


def uk_catalog_in(v2_owner_sessions: sessionmaker[Session]) -> Iterator[StoredCatalog]:
    """Yield the running UK catalog, and delete it with its policies afterwards."""
    with v2_owner_sessions.begin() as session:
        catalog = _store_uk_catalog(session)
    try:
        yield catalog
    finally:
        with v2_owner_sessions.begin() as session:
            _remove_v2_rows(session, catalog)


def emptied_v1_sessions(
    v1_sessions: sessionmaker[OrmSession],
) -> Iterator[sessionmaker[OrmSession]]:
    """Yield API v1's sessions with no stored policy, before and after the test."""

    def delete_rows() -> None:
        with v1_sessions.begin() as session:
            for model in (V1ReportOutput, V1Simulation, V1UserPolicy, V1Policy):
                session.execute(delete(model))

    delete_rows()
    try:
        yield v1_sessions
    finally:
        delete_rows()


def v1_policy_client(
    monkeypatch: pytest.MonkeyPatch, v1_sessions: sessionmaker[OrmSession]
) -> object:
    """Return a client of ``POST /{country}/policy`` that stores in MySQL only."""
    monkeypatch.setenv("DB_WRITE_POLICY", "cloud_sql")
    monkeypatch.setattr(
        policy_routes,
        "policy_service",
        PolicyService(
            v1_sessions, model_parameter_names=lambda _country_id: UK_PARAMETERS
        ),
    )
    flask_app = Flask(__name__)
    flask_app.register_blueprint(policy_routes.policy_bp)
    return flask_app.test_client()


def v2_client(v2_sessions: sessionmaker[Session]) -> TestClient:
    """Return a client of ``/v2/policies`` and ``/v2/dynamics`` on the UK catalog."""
    dependencies = NativeRouteDependencies(
        readiness_probe=lambda: True,
        gateway_client_factory=lambda: None,
        metadata_reader_factory=lambda: None,
        v2_policy_service_factory=lambda: V2PolicyService(
            PolicyDatabaseSession(v2_sessions),
            running_policyengine_version=RUNNING_VERSION,
        ),
        v2_dynamic_service_factory=lambda: V2DynamicService(
            DynamicDatabaseSession(v2_sessions),
            running_policyengine_version=RUNNING_VERSION,
        ),
    )
    settings = RouteImplementationSettings(
        health=RouteImplementation.FLASK_FALLBACK,
        specification=RouteImplementation.FLASK_FALLBACK,
        metadata=RouteImplementation.FLASK_FALLBACK,
    )
    return TestClient(
        create_asgi_app(
            Flask(__name__), dependencies=dependencies, route_settings=settings
        )
    )
