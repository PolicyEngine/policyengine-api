"""The stored policies that the path rewrite's integration tests run on.

``store_policies_under_old_paths`` stores API v1 policies, their API v2
copies, and the saved policies, reports, simulations and household jobs that
name them, as they were stored before the create routes gave policies current
names. ``every_row`` reads all of these tables, to compare them before and
after a run.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from sqlalchemy import inspect, select

from policyengine_api.data.v1_models import Policy as V1Policy
from policyengine_api.data.v1_models import ReportOutput as V1ReportOutput
from policyengine_api.data.v1_models import Simulation as V1Simulation
from policyengine_api.data.v1_models import UserPolicy as V1UserPolicy
from policyengine_api.data.v2.models import (
    Dataset,
    Dynamic,
    DynamicParameterValue,
    HouseholdJob,
    LegacyPolicyMapping,
    LegacyUserPolicyMapping,
    ParameterValue,
    Policy,
    Report,
    Simulation,
    User,
    UserPolicy,
    UserReportAssociation,
)
from policyengine_api.services.v2.dynamics.services import create_resolved_dynamic
from policyengine_api.services.v2.dynamics.transformations import (
    dynamic_creation_input,
)
from policyengine_api.services.v2.policies.services import create_resolved_policy
from policyengine_api.services.v2.policies.transformations import parse_legacy_period
from policyengine_api.services.v2.policies.types import (
    PolicyParameterValueInput,
    ResolvedPolicyCreationInput,
)
from policyengine_api.utils import hash_object
from tests.integration.simulation_rows import add_row
from tests.integration.stored_policy_rewrite_support import (
    ADDITIONAL_RATE,
    FIRST_PERIOD,
    INCOME_ELASTICITY,
    MAIN_RATE,
    OLD_ADDITIONAL_RATE,
    OLD_INCOME_ELASTICITY,
    OLD_MAIN_RATE,
    PERSONAL_ALLOWANCE,
    RUNNING_VERSION,
    SECOND_PERIOD,
    StoredCatalog,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session as OrmSession
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

# The API v1 IDs of the stored UK policies, by what each is for.
SAVED_AND_REPORTED = 1
SAME_CONTENT_OTHER_LABEL = 2
OLD_LABOUR_SUPPLY = 3
CURRENT_LABOUR_SUPPLY = 4
BOTH_NAMES_DIFFERENT_VALUES = 5
CURRENT_ADDITIONAL_RATE = 6
OLD_ADDITIONAL_RATE_POLICY = 7
WITHOUT_A_COPY = 8
NO_OLD_PATH = 9
BOTH_NAMES_SEPARATE_PERIODS = 10
# US policies: one names the payroll cap that a later task removes, the other
# the US's own labour-supply parameter, spelled as the UK's old one.
US_PAYROLL_CAP = 101
US_LABOR_SUPPLY = 102
OWNERS_DRAW_CAP = "gov.contrib.ssa.owners_draw.current_law_cap"

UK_POLICY_JSON: dict[int, dict[str, dict[str, float]]] = {
    SAVED_AND_REPORTED: {
        OLD_MAIN_RATE: {FIRST_PERIOD: 0.1, SECOND_PERIOD: 0.11},
        PERSONAL_ALLOWANCE: {FIRST_PERIOD: 15000},
    },
    SAME_CONTENT_OTHER_LABEL: {
        OLD_MAIN_RATE: {FIRST_PERIOD: 0.1, SECOND_PERIOD: 0.11},
        PERSONAL_ALLOWANCE: {FIRST_PERIOD: 15000},
    },
    OLD_LABOUR_SUPPLY: {OLD_INCOME_ELASTICITY: {FIRST_PERIOD: -0.05}},
    CURRENT_LABOUR_SUPPLY: {INCOME_ELASTICITY: {FIRST_PERIOD: -0.05}},
    BOTH_NAMES_DIFFERENT_VALUES: {
        OLD_MAIN_RATE: {FIRST_PERIOD: 0.1},
        MAIN_RATE: {FIRST_PERIOD: 0.2},
    },
    CURRENT_ADDITIONAL_RATE: {ADDITIONAL_RATE: {FIRST_PERIOD: 0.03}},
    OLD_ADDITIONAL_RATE_POLICY: {OLD_ADDITIONAL_RATE: {FIRST_PERIOD: 0.03}},
    WITHOUT_A_COPY: {OLD_MAIN_RATE: {FIRST_PERIOD: 0.2}},
    NO_OLD_PATH: {PERSONAL_ALLOWANCE: {FIRST_PERIOD: 14000}},
    BOTH_NAMES_SEPARATE_PERIODS: {
        OLD_MAIN_RATE: {FIRST_PERIOD: 0.1},
        MAIN_RATE: {SECOND_PERIOD: 0.2},
    },
}
US_POLICY_JSON = {
    US_PAYROLL_CAP: {OWNERS_DRAW_CAP: {FIRST_PERIOD: 176100}},
    US_LABOR_SUPPLY: {OLD_INCOME_ELASTICITY: {FIRST_PERIOD: -0.05}},
}
REWRITTEN_IDS = [
    SAVED_AND_REPORTED,
    SAME_CONTENT_OTHER_LABEL,
    OLD_LABOUR_SUPPLY,
    OLD_ADDITIONAL_RATE_POLICY,
    WITHOUT_A_COPY,
    BOTH_NAMES_SEPARATE_PERIODS,
]
# API v1's saved policy whose reform is SAME_CONTENT_OTHER_LABEL, and its report.
V1_USER_POLICY_ID = 501
V1_REPORT_ID = 701

V1_TABLES = (V1Policy, V1UserPolicy, V1Simulation, V1ReportOutput)
V2_TABLES = (
    LegacyPolicyMapping,
    LegacyUserPolicyMapping,
    UserPolicy,
    Report,
    Simulation,
    HouseholdJob,
    Policy,
    ParameterValue,
    Dynamic,
    DynamicParameterValue,
    UserReportAssociation,
)


@dataclass(frozen=True)
class StoredCopy:
    """An API v1 policy's copy: the API v2 policy and dynamic it maps to."""

    policy_id: UUID
    dynamic_id: UUID | None


@dataclass(frozen=True)
class StoredRows:
    """The API v2 rows the tests name.

    ``copies`` is by API v1 policy ID. ``unmapped_policy_id`` names an old path
    and has no API v1 policy. The saved policies are the rows of
    ``user_policies``, by what ties each to its policy.
    """

    copies: dict[int, StoredCopy]
    unmapped_policy_id: UUID
    saved_by_legacy_id: UUID
    saved_by_mirror: UUID
    saved_without_v1: UUID
    saved_of_left_policy: UUID
    saved_of_unmapped_policy: UUID
    report_id: UUID
    simulation_id: UUID
    household_job_id: UUID


def add_v1_policy(
    session: OrmSession,
    policy_id: int,
    policy_json: dict[str, Any],
    country_id: str = "uk",
) -> None:
    """Store an API v1 policy as it was sent, under its content's hash."""
    session.add(
        V1Policy(
            id=policy_id,
            country_id=country_id,
            label=f"Policy {policy_id}",
            api_version="2.180.0",
            policy_json=policy_json,
            policy_hash=hash_object(policy_json),
        )
    )


def _resolved_content(
    catalog: StoredCatalog, values_by_name: dict[str, dict[str, float]]
) -> ResolvedPolicyCreationInput:
    return ResolvedPolicyCreationInput(
        country_id="uk",
        tax_benefit_model_id=catalog.model_id,
        tax_benefit_model_version_id=catalog.version_id,
        policyengine_version=RUNNING_VERSION,
        parameter_values=[
            PolicyParameterValueInput(
                parameter_id=catalog.parameter_ids[name],
                value=value,
                start_date=parse_legacy_period(period)[0],
                end_date=parse_legacy_period(period)[1],
            )
            for name, periods in values_by_name.items()
            for period, value in periods.items()
        ],
    )


def add_v2_policy(
    session: Session, catalog: StoredCatalog, values_by_name: dict[str, Any]
) -> UUID:
    """Store an API v2 policy that sets the parameters under the names given."""
    return create_resolved_policy(
        session, _resolved_content(catalog, values_by_name)
    ).policy_id


def add_dynamic(
    session: Session, catalog: StoredCatalog, values_by_name: dict[str, Any]
) -> UUID:
    """Store an API v2 dynamic that sets the parameters under the names given."""
    return create_resolved_dynamic(
        session, dynamic_creation_input(_resolved_content(catalog, values_by_name))
    ).dynamic_id


def add_copy(
    session: Session, catalog: StoredCatalog, legacy_policy_id: int
) -> StoredCopy:
    """Store the copy that API v2 made of an API v1 policy before the change.

    It already gave the labour-supply parameters their current names, and kept
    the National Insurance ones as they were.
    """
    policy_json = UK_POLICY_JSON[legacy_policy_id]
    elasticities = [
        policy_json[name]
        for name in (OLD_INCOME_ELASTICITY, INCOME_ELASTICITY)
        if name in policy_json
    ]
    stored = StoredCopy(
        policy_id=add_v2_policy(session, catalog, {} if elasticities else policy_json),
        dynamic_id=(
            create_resolved_dynamic(
                session,
                dynamic_creation_input(
                    _resolved_content(catalog, {INCOME_ELASTICITY: elasticities[0]})
                ),
            ).dynamic_id
            if elasticities
            else None
        ),
    )
    session.add(
        LegacyPolicyMapping(
            country_id="uk",
            legacy_policy_id=legacy_policy_id,
            policy_id=stored.policy_id,
            dynamic_id=stored.dynamic_id,
            source_policy_hash=hash_object(policy_json),
        )
    )
    return stored


def _add_user_policy(
    session: Session, policy_id: UUID, legacy_policy_id: int | None = None
) -> UUID:
    """Store a saved policy of a new user."""
    user_id, user_policy_id = uuid4(), uuid4()
    add_row(session, User, id=user_id, primary_country="uk")
    add_row(
        session,
        UserPolicy,
        id=user_policy_id,
        user_id=user_id,
        policy_id=policy_id,
        legacy_policy_id=legacy_policy_id,
        country_id="uk",
        name="Saved policy",
    )
    return user_policy_id


def _add_calculations(
    session: Session, catalog: StoredCatalog, policy_id: UUID
) -> tuple[UUID, UUID, UUID]:
    """Store a report, its simulation and a household job of the policy."""
    dataset_id, simulation_id, report_id, job_id = (uuid4() for _ in range(4))
    add_row(
        session,
        Dataset,
        id=dataset_id,
        name="enhanced_frs_2023_24",
        year=2026,
        is_output_dataset=False,
        tax_benefit_model_version_id=catalog.version_id,
    )
    add_row(
        session,
        Simulation,
        id=simulation_id,
        simulation_type="economy",
        dataset_id=dataset_id,
        policy_id=policy_id,
        tax_benefit_model_version_id=catalog.version_id,
        year=2026,
    )
    add_row(
        session,
        Report,
        id=report_id,
        country="uk",
        type="economy",
        tax_benefit_model_id=catalog.model_id,
        policy_id=policy_id,
        reform_simulation_id=simulation_id,
        dataset_id=dataset_id,
        year=2026,
        inputs={},
    )
    add_row(
        session,
        HouseholdJob,
        id=job_id,
        country="uk",
        household_situation={"people": {"you": {"age": {"2026": 40}}}},
        year=2026,
        request_data={},
        policy_id=policy_id,
        tax_benefit_model_version_id=catalog.version_id,
        country_package_version="3.0.1",
        policyengine_version=RUNNING_VERSION,
    )
    return report_id, simulation_id, job_id


def _store_v1_rows(session: OrmSession) -> None:
    for country_id, policies in (("uk", UK_POLICY_JSON), ("us", US_POLICY_JSON)):
        for policy_id, policy_json in policies.items():
            add_v1_policy(session, policy_id, policy_json, country_id)
    session.add(
        V1UserPolicy(
            id=V1_USER_POLICY_ID,
            country_id="uk",
            reform_id=SAME_CONTENT_OTHER_LABEL,
            baseline_id=NO_OLD_PATH,
            user_id="a-signed-in-user",
            year="2026",
            geography="uk",
            number_of_provisions=2,
            api_version="2.180.0",
            added_date=1,
            updated_date=1,
        )
    )
    session.add(
        V1Simulation(
            id=601,
            country_id="uk",
            api_version="2.180.0",
            population_id="uk",
            population_type="geography",
            policy_id=SAVED_AND_REPORTED,
        )
    )
    session.add(
        V1ReportOutput(
            id=V1_REPORT_ID,
            country_id="uk",
            simulation_1_id=601,
            api_version="2.180.0",
        )
    )


def store_policies_under_old_paths(
    v1_sessions: sessionmaker[OrmSession],
    v2_owner_sessions: sessionmaker[Session],
    catalog: StoredCatalog,
) -> StoredRows:
    """Store every policy above, and the rows that name them."""
    with v1_sessions.begin() as session:
        _store_v1_rows(session)
    with v2_owner_sessions.begin() as session:
        copies = {
            legacy_policy_id: add_copy(session, catalog, legacy_policy_id)
            for legacy_policy_id in UK_POLICY_JSON
            if legacy_policy_id != WITHOUT_A_COPY
        }
        shared_copy_id = copies[SAVED_AND_REPORTED].policy_id
        unmapped_policy_id = add_v2_policy(
            session, catalog, {OLD_MAIN_RATE: {FIRST_PERIOD: 0.3}}
        )
        saved_by_mirror = _add_user_policy(session, shared_copy_id)
        session.add(
            LegacyUserPolicyMapping(
                country_id="uk",
                legacy_user_policy_id=V1_USER_POLICY_ID,
                user_policy_id=saved_by_mirror,
                fingerprint_version=1,
                fingerprint_sha256="0" * 64,
            )
        )
        report_id, simulation_id, job_id = _add_calculations(
            session, catalog, shared_copy_id
        )
        return StoredRows(
            copies=copies,
            unmapped_policy_id=unmapped_policy_id,
            saved_by_legacy_id=_add_user_policy(
                session, shared_copy_id, SAVED_AND_REPORTED
            ),
            saved_by_mirror=saved_by_mirror,
            saved_without_v1=_add_user_policy(session, shared_copy_id),
            saved_of_left_policy=_add_user_policy(
                session,
                copies[BOTH_NAMES_DIFFERENT_VALUES].policy_id,
                BOTH_NAMES_DIFFERENT_VALUES,
            ),
            saved_of_unmapped_policy=_add_user_policy(session, unmapped_policy_id),
            report_id=report_id,
            simulation_id=simulation_id,
            household_job_id=job_id,
        )


def _rows(session: OrmSession, model: type[Any]) -> list[dict[str, Any]]:
    names = [attribute.key for attribute in inspect(model).column_attrs]
    return [
        {name: getattr(row, name) for name in names}
        for row in session.scalars(select(model).order_by(model.id))
    ]


def every_row(
    v1_sessions: sessionmaker[OrmSession], v2_sessions: sessionmaker[Session]
) -> dict[str, list[dict[str, Any]]]:
    """Return the whole content of every table the policies touch, by table."""
    with v1_sessions() as v1_session, v2_sessions() as v2_session:
        return {
            f"{api}.{model.__tablename__}": _rows(session, model)
            for api, session, models in (
                ("v1", v1_session, V1_TABLES),
                ("v2", v2_session, V2_TABLES),
            )
            for model in models
        }
