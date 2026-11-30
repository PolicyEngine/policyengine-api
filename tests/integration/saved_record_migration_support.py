"""Rows, stand-ins and helpers of the saved-record migration's integration tests.

API v1's rows are in MySQL and API v2's tables in PostgreSQL, where the
command runs as API v1's runtime role, as it does in staging and production.
A stand-in for the simulation service records each report definition it is
sent and stores a report row for it, as the simulation service would, after
checking that the policies, dynamics and household the definition names are
already committed. The test modules wrap ``runtime_role_sessions`` and
``stored_rows_in`` in fixtures.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select
from sqlmodel import col

from policyengine_api.data.v1_models import Household as V1Household
from policyengine_api.data.v1_models import Policy as V1Policy
from policyengine_api.data.v1_models import ReportOutput as V1ReportOutput
from policyengine_api.data.v1_models import ReportOutputRun as V1ReportOutputRun
from policyengine_api.data.v1_models import Simulation as V1Simulation
from policyengine_api.data.v2.database import build_v2_session_factory
from policyengine_api.data.v2.models import (
    Dynamic,
    DynamicParameter,
    DynamicParameterValue,
    Household,
    LegacyHouseholdMapping,
    LegacyPolicyMapping,
    Parameter,
    ParameterValue,
    Policy,
    TaxBenefitModel,
    TaxBenefitModelVersion,
    User,
    UserDynamic,
    UserHouseholdAssociation,
    UserPolicy,
    UserReportAssociation,
    UserSimulationAssociation,
)
from policyengine_api.services.v2.saved_record_migration.database_session import (
    SavedRecordMigrationDatabaseSession,
    V1RecordDatabaseSession,
)
from policyengine_api.services.v2.saved_record_migration.services import (
    V2SavedRecordMigrationService,
)
from policyengine_api.services.v2.saved_record_migration.types import (
    ApiV2ReportDefinition,
    ApiV2ReportKind,
    MigrationOptions,
    MigrationRun,
    SavedRecordKind,
)
from policyengine_api.services.v2.saved_record_migration.validators import (
    ReportSubmissionRefusedError,
)
from tests.integration.simulation_rows import add_row
from tests.integration.stored_report_rows import (
    CatalogRows,
    delete_catalog,
    store_catalog,
    store_report,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from sqlalchemy.orm import Session as OrmSession
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.conftest import ManagedV2Roles

# A catalog version of its own, so it meets no other test's catalog.
RUNNING_VERSION = "940.1.0"
CTC_AMOUNT = "gov.irs.credits.ctc.amount.base"
EITC_RATE = "gov.irs.credits.eitc.phase_in_rate"
INCOME_ELASTICITY = "gov.simulation.labor_supply_responses.elasticities.income"
REMOVED_PARAMETER = "gov.simulation.reported_snap"
OTHER_REMOVED_PARAMETER = "gov.irs.credits.eitc.removed_rate"
PERIOD = "2026-01-01.2100-12-31"
REFUSAL_CODE = "unknown_household"
# What a database error's second line holds: the statement and the row's values.
ROW_CONTENTS = "[parameters: {'household_json': 'a person's details'}]"

# API v1 IDs, chosen high so they don't meet other tests' rows.
CURRENT_LAW = 940_100
CTC_REFORM = 940_101
CTC_REFORM_WITH_ELASTICITY = 940_102
CTC_REFORM_WITH_REMOVED_PARAMETER = 940_103
ONLY_REMOVED_PARAMETER = 940_104
EITC_REFORM_WITH_OTHER_REMOVED_PARAMETER = 940_105
V1_HOUSEHOLD = 940_501
ECONOMY_REPORT = 940_301
HOUSEHOLD_REPORT = 940_303
MISSING_PARAMETER_REPORT = 940_304
UNKNOWN_REGION_REPORT = 940_305
EVERY_PARAMETER_MISSING_REPORT = 940_306
BASELINE_MISSING_REPORT = 940_307
SAVED_SIMULATION = 940_211
V1_POLICIES = {
    CURRENT_LAW: {},
    CTC_REFORM: {CTC_AMOUNT: {PERIOD: 3000}},
    CTC_REFORM_WITH_ELASTICITY: {
        CTC_AMOUNT: {PERIOD: 3500},
        INCOME_ELASTICITY: {PERIOD: 0.1},
    },
    CTC_REFORM_WITH_REMOVED_PARAMETER: {
        EITC_RATE: {PERIOD: 0.4},
        REMOVED_PARAMETER: {PERIOD: True},
    },
    ONLY_REMOVED_PARAMETER: {REMOVED_PARAMETER: {PERIOD: True}},
    EITC_REFORM_WITH_OTHER_REMOVED_PARAMETER: {
        EITC_RATE: {PERIOD: 0.3},
        OTHER_REMOVED_PARAMETER: {PERIOD: 0.1},
    },
}
# Each API v1 simulation: its population type, population and policy.
V1_SIMULATIONS = {
    940_201: ("geography", "us", CURRENT_LAW),
    940_202: ("geography", "us", CTC_REFORM_WITH_ELASTICITY),
    940_203: ("household", str(V1_HOUSEHOLD), CURRENT_LAW),
    940_204: ("household", str(V1_HOUSEHOLD), CTC_REFORM),
    940_205: ("geography", "us", CTC_REFORM_WITH_REMOVED_PARAMETER),
    940_206: ("geography", "state/zz", CURRENT_LAW),
    940_207: ("geography", "state/zz", CTC_REFORM),
    940_208: ("geography", "us", ONLY_REMOVED_PARAMETER),
    940_209: ("geography", "us", EITC_REFORM_WITH_OTHER_REMOVED_PARAMETER),
    940_210: ("geography", "us", CTC_REFORM),
}
# Each API v1 report output: its two simulations.
V1_REPORTS = {
    ECONOMY_REPORT: (940_201, 940_202),
    HOUSEHOLD_REPORT: (940_203, 940_204),
    MISSING_PARAMETER_REPORT: (940_201, 940_205),
    UNKNOWN_REGION_REPORT: (940_206, 940_207),
    # A reform whose every parameter is missing, compared with a baseline
    # that sets one that still exists and another that is missing.
    EVERY_PARAMETER_MISSING_REPORT: (940_209, 940_208),
    # A baseline whose every parameter is missing, and a reform that is whole.
    BASELINE_MISSING_REPORT: (940_208, 940_210),
}


def _household_document() -> dict[str, object]:
    members = {"members": ["adult"]}
    return {
        "people": {"adult": {"age": {"2026": 41}}},
        "households": {"home": members},
        "families": {"family": members},
        "tax_units": {"tax unit": members},
        "spm_units": {"spm unit": members},
        "marital_units": {"marital unit": members},
    }


def _store_v1_records(v1_sessions: sessionmaker[OrmSession]) -> None:
    _delete_v1_records(v1_sessions)
    with v1_sessions.begin() as session:
        for policy_id, policy_json in V1_POLICIES.items():
            session.add(
                V1Policy(
                    id=policy_id,
                    country_id="us",
                    label=f"API v1 policy {policy_id}",
                    api_version="1.0.0",
                    policy_json=policy_json,
                    policy_hash=f"d4-1-hash-{policy_id}",
                )
            )
        session.add(
            V1Household(
                id=V1_HOUSEHOLD,
                country_id="us",
                label="API v1 household",
                api_version="1.0.0",
                household_json=_household_document(),
                household_hash="d4-1-household-hash",
            )
        )
        for simulation_id, (kind, population, policy_id) in V1_SIMULATIONS.items():
            session.add(
                V1Simulation(
                    id=simulation_id,
                    country_id="us",
                    api_version="1.0.0",
                    population_type=kind,
                    population_id=population,
                    policy_id=policy_id,
                )
            )
        for report_id, (first, second) in V1_REPORTS.items():
            session.add(
                V1ReportOutput(
                    id=report_id,
                    country_id="us",
                    simulation_1_id=first,
                    simulation_2_id=second,
                    api_version="1.0.0",
                    year="2026",
                )
            )


def _delete_v1_records(v1_sessions: sessionmaker[OrmSession]) -> None:
    with v1_sessions.begin() as session:
        session.execute(
            delete(V1ReportOutputRun).where(
                V1ReportOutputRun.report_output_id.in_(list(V1_REPORTS))
            )
        )
        session.execute(
            delete(V1ReportOutput).where(V1ReportOutput.id.in_(list(V1_REPORTS)))
        )
        session.execute(
            delete(V1Simulation).where(V1Simulation.id.in_(list(V1_SIMULATIONS)))
        )
        session.execute(delete(V1Household).where(V1Household.id == V1_HOUSEHOLD))
        session.execute(delete(V1Policy).where(V1Policy.id.in_(list(V1_POLICIES))))


@dataclass
class ApiV2Rows:
    """The rows each test stores in the API v2 tables, to delete after."""

    model_id: UUID
    created_model: bool
    version_id: UUID
    first_user: UUID
    second_user: UUID
    report_catalog: CatalogRows | None = None


@dataclass
class RecordingSimulationService:
    """Stands in for the simulation service's find-or-create of reports by key.

    Each definition gets one report row, stored as the database's owner, and
    the same definition gets the same report again. ``refused`` lists the
    kinds of definition it refuses, as the simulation service answers 400,
    and ``broken`` those it fails on with an error the migration doesn't
    expect. ``while_answering`` runs before it answers, as a user's change
    to a saved row would.
    """

    owner_sessions: sessionmaker[Session]
    catalog: CatalogRows
    definitions: list[ApiV2ReportDefinition] = field(default_factory=list)
    reports: dict[ApiV2ReportDefinition, UUID] = field(default_factory=dict)
    refused: set[ApiV2ReportKind] = field(default_factory=set)
    broken: set[ApiV2ReportKind] = field(default_factory=set)
    while_answering: Callable[[], None] | None = None

    def find_or_create_report(self, definition: ApiV2ReportDefinition) -> UUID:
        self.definitions.append(definition)
        with self.owner_sessions() as session:
            # The simulation service reads what the definition names itself,
            # so it must already be committed.
            for side in (definition.baseline, definition.reform):
                if side is not None and side.policy_id is not None:
                    assert session.get(Policy, side.policy_id) is not None
                if side is not None and side.dynamic_id is not None:
                    assert session.get(Dynamic, side.dynamic_id) is not None
            if definition.household_id is not None:
                assert session.get(Household, definition.household_id) is not None
        if definition.kind in self.refused:
            message = "the simulation service refused the household report"
            raise ReportSubmissionRefusedError(REFUSAL_CODE, message)
        if definition.kind in self.broken:
            message = f"the stand-in simulation service broke\n{ROW_CONTENTS}"
            raise RuntimeError(message)
        if self.while_answering is not None:
            self.while_answering()
        if definition not in self.reports:
            with self.owner_sessions.begin() as session:
                self.reports[definition] = store_report(session, self.catalog).report_id
        return self.reports[definition]


def runtime_role_sessions(
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
    managed_v2_roles: ManagedV2Roles,
) -> sessionmaker[Session]:
    return v2_sessions_as_role(managed_v2_roles.runtime)


def stored_rows_in(
    v1_sessions: sessionmaker[OrmSession],
    v2_owner_sessions: sessionmaker[Session],
) -> Iterator[ApiV2Rows]:
    _store_v1_records(v1_sessions)
    with v2_owner_sessions.begin() as session:
        model_id = session.scalar(
            select(TaxBenefitModel.id).where(
                col(TaxBenefitModel.name) == "policyengine-us"
            )
        )
        created_model = model_id is None
        if model_id is None:
            model_id = uuid4()
            add_row(session, TaxBenefitModel, id=model_id, name="policyengine-us")
        version_id = uuid4()
        add_row(
            session,
            TaxBenefitModelVersion,
            id=version_id,
            model_id=model_id,
            version=RUNNING_VERSION,
            current_law_id=1,
            metadata_time_periods=[2026],
        )
        for name in (CTC_AMOUNT, EITC_RATE):
            add_row(
                session,
                Parameter,
                id=uuid4(),
                name=name,
                tax_benefit_model_version_id=version_id,
            )
        add_row(
            session,
            DynamicParameter,
            id=uuid4(),
            name=INCOME_ELASTICITY,
            tax_benefit_model_version_id=version_id,
        )
        rows = ApiV2Rows(
            model_id=model_id,
            created_model=created_model,
            version_id=version_id,
            first_user=uuid4(),
            second_user=uuid4(),
        )
        for user_id in (rows.first_user, rows.second_user):
            add_row(session, User, id=user_id, primary_country="us")
        rows.report_catalog = store_catalog(session, "us")
    try:
        yield rows
    finally:
        _delete_api_v2_rows(v2_owner_sessions, rows)
        _delete_v1_records(v1_sessions)


def _delete_api_v2_rows(owner_sessions: sessionmaker[Session], rows: ApiV2Rows) -> None:
    users = [rows.first_user, rows.second_user]
    with owner_sessions.begin() as session:
        for model in (
            UserReportAssociation,
            UserSimulationAssociation,
            UserHouseholdAssociation,
            UserDynamic,
            UserPolicy,
        ):
            session.execute(delete(model).where(col(model.user_id).in_(users)))
        session.execute(delete(User).where(col(User.id).in_(users)))
        session.execute(
            delete(LegacyPolicyMapping).where(
                col(LegacyPolicyMapping.legacy_policy_id).in_(list(V1_POLICIES))
            )
        )
        # The household copy is deleted after its mapping, which names it.
        households = list(
            session.scalars(
                select(LegacyHouseholdMapping.household_id).where(
                    col(LegacyHouseholdMapping.legacy_household_id) == V1_HOUSEHOLD
                )
            )
        )
        session.execute(
            delete(LegacyHouseholdMapping).where(
                col(LegacyHouseholdMapping.legacy_household_id) == V1_HOUSEHOLD
            )
        )
        if rows.report_catalog is not None:
            delete_catalog(session, rows.report_catalog)
        version_policies = select(Policy.id).where(
            col(Policy.tax_benefit_model_version_id) == rows.version_id
        )
        version_dynamics = select(Dynamic.id).where(
            col(Dynamic.tax_benefit_model_version_id) == rows.version_id
        )
        session.execute(
            delete(ParameterValue).where(
                col(ParameterValue.policy_id).in_(version_policies)
            )
        )
        session.execute(
            delete(DynamicParameterValue).where(
                col(DynamicParameterValue.dynamic_id).in_(version_dynamics)
            )
        )
        session.execute(
            delete(Policy).where(
                col(Policy.tax_benefit_model_version_id) == rows.version_id
            )
        )
        session.execute(
            delete(Dynamic).where(
                col(Dynamic.tax_benefit_model_version_id) == rows.version_id
            )
        )
        session.execute(delete(Household).where(col(Household.id).in_(households)))
        session.execute(
            delete(TaxBenefitModelVersion).where(
                col(TaxBenefitModelVersion.id) == rows.version_id
            )
        )
        if rows.created_model:
            session.execute(
                delete(TaxBenefitModel).where(col(TaxBenefitModel.id) == rows.model_id)
            )


def save_row(
    owner_sessions: sessionmaker[Session], model: type, **values: object
) -> UUID:
    row_id = uuid4()
    with owner_sessions.begin() as session:
        add_row(session, model, id=row_id, country_id="us", **values)
    return row_id


def migration_service(
    runtime_sessions: sessionmaker[Session],
    v1_sessions: sessionmaker[OrmSession],
    simulation_service: RecordingSimulationService,
) -> V2SavedRecordMigrationService:
    return V2SavedRecordMigrationService(
        SavedRecordMigrationDatabaseSession(runtime_sessions),
        V1RecordDatabaseSession(v1_sessions),
        report_submitter=simulation_service,
        running_policyengine_version=RUNNING_VERSION,
    )


def read_only_sessions(sessions: sessionmaker[Session]) -> sessionmaker[Session]:
    """Return the same role's sessions with every transaction READ ONLY.

    The command opens a dry run's sessions this way, so PostgreSQL refuses
    any write it tried.
    """
    engine = sessions.kw["bind"]
    return build_v2_session_factory(engine.execution_options(postgresql_readonly=True))


def simulation_service_for(
    owner_sessions: sessionmaker[Session], rows: ApiV2Rows
) -> RecordingSimulationService:
    assert rows.report_catalog is not None
    return RecordingSimulationService(owner_sessions, rows.report_catalog)


def migrate(
    service: V2SavedRecordMigrationService,
    rows: ApiV2Rows,
    **options: object,
) -> MigrationRun:
    return service.migrate(
        MigrationOptions(
            user_ids=(rows.first_user, rows.second_user),
            **{"apply": True, **options},
        )
    )


def result_of(run: MigrationRun, row_id: UUID):
    (result,) = [result for result in run.results if result.row_id == row_id]
    return result


def remaining_of(run: MigrationRun, kind: SavedRecordKind):
    (remaining,) = [item for item in run.closing_check.remaining if item.kind is kind]
    return remaining


def policy_values(owner_sessions: sessionmaker[Session], policy_id: UUID) -> set:
    with owner_sessions() as session:
        return set(
            session.execute(
                select(Parameter.name, ParameterValue.value_json)
                .join(Parameter, col(Parameter.id) == col(ParameterValue.parameter_id))
                .where(col(ParameterValue.policy_id) == policy_id)
            ).all()
        )


def dynamic_values(owner_sessions: sessionmaker[Session], dynamic_id: UUID) -> set:
    with owner_sessions() as session:
        return set(
            session.execute(
                select(DynamicParameter.name, DynamicParameterValue.value_json)
                .join(
                    DynamicParameter,
                    col(DynamicParameter.id)
                    == col(DynamicParameterValue.dynamic_parameter_id),
                )
                .where(col(DynamicParameterValue.dynamic_id) == dynamic_id)
            ).all()
        )


def policy_mapping(owner_sessions: sessionmaker[Session], legacy_policy_id: int):
    with owner_sessions() as session:
        return session.scalar(
            select(LegacyPolicyMapping).where(
                col(LegacyPolicyMapping.legacy_policy_id) == legacy_policy_id
            )
        )


def stored_row(owner_sessions: sessionmaker[Session], model: type, row_id: UUID):
    with owner_sessions() as session:
        row = session.get(model, row_id)
        session.expunge_all()
        return row


def row_counts(owner_sessions: sessionmaker[Session]) -> dict[str, int]:
    with owner_sessions() as session:
        return {
            model.__name__: session.scalar(select(func.count()).select_from(model))
            for model in (
                Policy,
                Dynamic,
                Household,
                LegacyPolicyMapping,
                LegacyHouseholdMapping,
                UserDynamic,
            )
        }


RUN_VERSIONS = {"country_package_version": "2.2.2", "policyengine_version": "6.20.0"}


def store_v1_result(
    v1_sessions: sessionmaker[OrmSession],
    report_id: int,
    *,
    budgetary_impact: float,
    country_package_version: str,
) -> None:
    """Give an API v1 report output a stored result from a run on a package version."""
    run_id = str(uuid4())
    with v1_sessions.begin() as session:
        session.add(
            V1ReportOutputRun(
                id=run_id,
                report_output_id=report_id,
                run_sequence=1,
                status="complete",
                trigger_type="initial",
                country_package_version=country_package_version,
            )
        )
        report = session.get(V1ReportOutput, report_id)
        assert report is not None
        report.output = {"budget": {"budgetary_impact": budgetary_impact}}
        report.status = "complete"
        report.latest_successful_run_id = run_id
