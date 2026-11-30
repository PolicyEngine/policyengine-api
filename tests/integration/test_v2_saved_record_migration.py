"""The one-time migration of saved records' API v1 references (D4 · 1).

API v1's rows are in MySQL and the API v2 tables in PostgreSQL, where the
command runs as API v1's runtime role, as it does in staging and production.
A stand-in for the simulation service records each report definition it is
sent and stores a report row for it, as the simulation service would, after
checking that the policies, dynamics and household the definition names are
already committed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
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
    FailureReason,
    MigrationOptions,
    MigrationRun,
    PolicySide,
    RowOutcome,
    SavedRecordKind,
)
from policyengine_api.services.v2.saved_record_migration.validators import (
    ReportSubmissionRefusedError,
)
from tests.fixtures.economy_results import us_economy_result
from tests.integration.simulation_rows import add_row
from tests.integration.stored_report_rows import (
    CatalogRows,
    RunSettings,
    delete_catalog,
    store_catalog,
    store_report,
    store_report_run,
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
            message = "the stand-in simulation service broke"
            raise RuntimeError(message)
        if self.while_answering is not None:
            self.while_answering()
        if definition not in self.reports:
            with self.owner_sessions.begin() as session:
                self.reports[definition] = store_report(session, self.catalog).report_id
        return self.reports[definition]


@pytest.fixture
def runtime_sessions(
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
    managed_v2_roles: ManagedV2Roles,
) -> sessionmaker[Session]:
    return v2_sessions_as_role(managed_v2_roles.runtime)


@pytest.fixture
def stored_rows(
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


def _save(owner_sessions: sessionmaker[Session], model: type, **values: object) -> UUID:
    row_id = uuid4()
    with owner_sessions.begin() as session:
        add_row(session, model, id=row_id, country_id="us", **values)
    return row_id


def _service(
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


def _read_only(sessions: sessionmaker[Session]) -> sessionmaker[Session]:
    """Return the same role's sessions with every transaction READ ONLY.

    The command opens a dry run's sessions this way, so PostgreSQL refuses
    any write it tried.
    """
    engine = sessions.kw["bind"]
    return build_v2_session_factory(engine.execution_options(postgresql_readonly=True))


def _simulation_service(
    owner_sessions: sessionmaker[Session], rows: ApiV2Rows
) -> RecordingSimulationService:
    assert rows.report_catalog is not None
    return RecordingSimulationService(owner_sessions, rows.report_catalog)


def _migrate(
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


def _result(run: MigrationRun, row_id: UUID):
    (result,) = [result for result in run.results if result.row_id == row_id]
    return result


def _remaining(run: MigrationRun, kind: SavedRecordKind):
    (remaining,) = [item for item in run.closing_check.remaining if item.kind is kind]
    return remaining


def _policy_values(owner_sessions: sessionmaker[Session], policy_id: UUID) -> set:
    with owner_sessions() as session:
        return set(
            session.execute(
                select(Parameter.name, ParameterValue.value_json)
                .join(Parameter, col(Parameter.id) == col(ParameterValue.parameter_id))
                .where(col(ParameterValue.policy_id) == policy_id)
            ).all()
        )


def _dynamic_values(owner_sessions: sessionmaker[Session], dynamic_id: UUID) -> set:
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


def _mapping(owner_sessions: sessionmaker[Session], legacy_policy_id: int):
    with owner_sessions() as session:
        return session.scalar(
            select(LegacyPolicyMapping).where(
                col(LegacyPolicyMapping.legacy_policy_id) == legacy_policy_id
            )
        )


def _row(owner_sessions: sessionmaker[Session], model: type, row_id: UUID):
    with owner_sessions() as session:
        row = session.get(model, row_id)
        session.expunge_all()
        return row


# Saved reforms.


def test_a_saved_reform_is_pointed_at_its_v1_policy_s_copy(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = _save(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM,
        name="Bigger CTC",
    )
    service = _service(
        runtime_sessions,
        v1_sessions,
        _simulation_service(v2_owner_sessions, stored_rows),
    )

    run = _migrate(service, stored_rows)

    mapping = _mapping(v2_owner_sessions, CTC_REFORM)
    assert mapping is not None
    assert mapping.dynamic_id is None
    row = _row(v2_owner_sessions, UserPolicy, saved)
    assert (row.policy_id, row.legacy_policy_id) == (mapping.policy_id, CTC_REFORM)
    result = _result(run, saved)
    assert result.outcome is RowOutcome.MIGRATED
    assert result.api_v2_id == mapping.policy_id
    assert result.saved_dynamic_id is None
    assert _policy_values(v2_owner_sessions, mapping.policy_id) == {(CTC_AMOUNT, 3000)}
    assert run.closing_check.passed


def test_model_assumptions_become_a_dynamic_and_a_saved_dynamic_with_its_name(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = _save(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM_WITH_ELASTICITY,
        name="CTC with responses",
        description="With labour supply responses",
    )
    service = _service(
        runtime_sessions,
        v1_sessions,
        _simulation_service(v2_owner_sessions, stored_rows),
    )

    run = _migrate(service, stored_rows)

    mapping = _mapping(v2_owner_sessions, CTC_REFORM_WITH_ELASTICITY)
    assert mapping is not None
    assert mapping.dynamic_id is not None
    assert _policy_values(v2_owner_sessions, mapping.policy_id) == {(CTC_AMOUNT, 3500)}
    assert _dynamic_values(v2_owner_sessions, mapping.dynamic_id) == {
        (INCOME_ELASTICITY, 0.1)
    }
    result = _result(run, saved)
    assert result.saved_dynamic_id is not None
    saved_dynamic = _row(v2_owner_sessions, UserDynamic, result.saved_dynamic_id)
    assert (
        saved_dynamic.user_id,
        saved_dynamic.country_id,
        saved_dynamic.dynamic_id,
        saved_dynamic.name,
        saved_dynamic.description,
    ) == (
        stored_rows.first_user,
        "us",
        mapping.dynamic_id,
        "CTC with responses",
        "With labour supply responses",
    )
    assert _row(v2_owner_sessions, UserPolicy, saved).policy_id == mapping.policy_id


def test_a_saved_reform_with_a_missing_parameter_is_left_and_listed(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = _save(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM_WITH_REMOVED_PARAMETER,
    )
    service = _service(
        runtime_sessions,
        v1_sessions,
        _simulation_service(v2_owner_sessions, stored_rows),
    )

    run = _migrate(service, stored_rows)

    result = _result(run, saved)
    assert result.outcome is RowOutcome.MISSING_PARAMETERS
    assert result.missing_parameters == (REMOVED_PARAMETER,)
    assert _row(v2_owner_sessions, UserPolicy, saved).policy_id is None
    assert _mapping(v2_owner_sessions, CTC_REFORM_WITH_REMOVED_PARAMETER) is None
    assert _remaining(run, SavedRecordKind.SAVED_REFORM).missing_parameters == 1
    assert run.closing_check.passed


def test_the_second_mode_keeps_the_parameters_that_still_exist(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    partly_missing = _save(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM_WITH_REMOVED_PARAMETER,
    )
    wholly_missing = _save(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=ONLY_REMOVED_PARAMETER,
    )
    service = _service(
        runtime_sessions,
        v1_sessions,
        _simulation_service(v2_owner_sessions, stored_rows),
    )

    run = _migrate(service, stored_rows, drop_missing_parameters=True)

    migrated = _result(run, partly_missing)
    assert migrated.outcome is RowOutcome.MIGRATED
    assert migrated.dropped_parameters == (REMOVED_PARAMETER,)
    assert migrated.api_v2_id is not None
    assert _policy_values(v2_owner_sessions, migrated.api_v2_id) == {(EITC_RATE, 0.4)}
    row = _row(v2_owner_sessions, UserPolicy, partly_missing)
    assert row.policy_id == migrated.api_v2_id
    # The kept policy isn't the API v1 policy's copy, so the API v1 ID gets no mapping.
    assert _mapping(v2_owner_sessions, CTC_REFORM_WITH_REMOVED_PARAMETER) is None
    left = _result(run, wholly_missing)
    assert left.outcome is RowOutcome.EVERY_PARAMETER_MISSING
    assert left.missing_parameters == (REMOVED_PARAMETER,)
    assert _row(v2_owner_sessions, UserPolicy, wholly_missing).policy_id is None
    assert _remaining(run, SavedRecordKind.SAVED_REFORM).every_parameter_missing == 1
    assert run.closing_check.passed


# Saved households and saved simulations.


def test_a_saved_household_is_pointed_at_its_v1_household_s_copy(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = _save(
        v2_owner_sessions,
        UserHouseholdAssociation,
        user_id=stored_rows.first_user,
        legacy_household_id=V1_HOUSEHOLD,
        name="My household",
    )
    service = _service(
        runtime_sessions,
        v1_sessions,
        _simulation_service(v2_owner_sessions, stored_rows),
    )

    run = _migrate(service, stored_rows)

    with v2_owner_sessions() as session:
        household_id = session.scalar(
            select(LegacyHouseholdMapping.household_id).where(
                col(LegacyHouseholdMapping.legacy_household_id) == V1_HOUSEHOLD
            )
        )
    assert household_id is not None
    row = _row(v2_owner_sessions, UserHouseholdAssociation, saved)
    assert (row.household_id, row.legacy_household_id) == (household_id, V1_HOUSEHOLD)
    assert _result(run, saved).api_v2_id == household_id
    assert run.closing_check.passed


def test_a_saved_simulation_is_listed_and_not_migrated(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = _save(
        v2_owner_sessions,
        UserSimulationAssociation,
        user_id=stored_rows.first_user,
        legacy_simulation_id=SAVED_SIMULATION,
    )
    service = _service(
        runtime_sessions,
        v1_sessions,
        _simulation_service(v2_owner_sessions, stored_rows),
    )

    run = _migrate(service, stored_rows)

    assert _result(run, saved).outcome is RowOutcome.NOT_MIGRATED
    assert (
        _row(v2_owner_sessions, UserSimulationAssociation, saved).simulation_id is None
    )
    assert _remaining(run, SavedRecordKind.SAVED_SIMULATION).not_migrated == 1
    assert run.closing_check.passed


# Saved reports.


def test_identical_v1_reports_share_one_report_with_each_side_split(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    first = _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=ECONOMY_REPORT,
        name="CTC report",
    )
    second = _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.second_user,
        legacy_report_id=ECONOMY_REPORT,
        name="Same report, another user",
    )
    simulation_service = _simulation_service(v2_owner_sessions, stored_rows)
    service = _service(runtime_sessions, v1_sessions, simulation_service)

    run = _migrate(service, stored_rows)

    mapping = _mapping(v2_owner_sessions, CTC_REFORM_WITH_ELASTICITY)
    assert mapping is not None
    assert simulation_service.definitions == [
        ApiV2ReportDefinition(
            country_id="us",
            kind=ApiV2ReportKind.ECONOMY,
            baseline=PolicySide(policy_id=None, dynamic_id=None),
            reform=PolicySide(
                policy_id=mapping.policy_id, dynamic_id=mapping.dynamic_id
            ),
            year=2026,
            region_code="us",
            budget_window_size=None,
            household_id=None,
        )
    ]
    (report_id,) = simulation_service.reports.values()
    for row_id, name in ((first, "CTC report"), (second, "Same report, another user")):
        row = _row(v2_owner_sessions, UserReportAssociation, row_id)
        assert (row.report_id, row.legacy_report_id, row.name) == (
            report_id,
            ECONOMY_REPORT,
            name,
        )
        assert _result(run, row_id).api_v2_id == report_id
    assert run.closing_check.passed


def test_a_saved_budget_window_becomes_a_budget_window_report(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=ECONOMY_REPORT,
        budget_window_years=10,
    )
    simulation_service = _simulation_service(v2_owner_sessions, stored_rows)
    service = _service(runtime_sessions, v1_sessions, simulation_service)

    run = _migrate(service, stored_rows)

    (definition,) = simulation_service.definitions
    assert definition.kind is ApiV2ReportKind.BUDGET_WINDOW
    assert (definition.year, definition.budget_window_size) == (2026, 10)
    row = _row(v2_owner_sessions, UserReportAssociation, saved)
    assert row.report_id == simulation_service.reports[definition]
    assert row.budget_window_years == 10
    assert _result(run, saved).outcome is RowOutcome.MIGRATED


def test_a_household_report_names_the_household_s_copy(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=HOUSEHOLD_REPORT,
    )
    simulation_service = _simulation_service(v2_owner_sessions, stored_rows)
    service = _service(runtime_sessions, v1_sessions, simulation_service)

    run = _migrate(service, stored_rows)

    household_mapping_id = None
    with v2_owner_sessions() as session:
        household_mapping_id = session.scalar(
            select(LegacyHouseholdMapping.household_id).where(
                col(LegacyHouseholdMapping.legacy_household_id) == V1_HOUSEHOLD
            )
        )
    reform_mapping = _mapping(v2_owner_sessions, CTC_REFORM)
    assert reform_mapping is not None
    assert simulation_service.definitions == [
        ApiV2ReportDefinition(
            country_id="us",
            kind=ApiV2ReportKind.HOUSEHOLD,
            baseline=PolicySide(policy_id=None, dynamic_id=None),
            reform=PolicySide(policy_id=reform_mapping.policy_id, dynamic_id=None),
            year=None,
            region_code=None,
            budget_window_size=None,
            household_id=household_mapping_id,
        )
    ]
    assert _result(run, saved).outcome is RowOutcome.MIGRATED
    assert _row(v2_owner_sessions, UserReportAssociation, saved).report_id is not None


def test_reports_that_cant_migrate_are_left_with_a_reason(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    missing_parameter = _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=MISSING_PARAMETER_REPORT,
    )
    unknown_region = _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=UNKNOWN_REGION_REPORT,
    )
    refused = _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=HOUSEHOLD_REPORT,
    )
    no_v1_report = _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=940_399,
    )
    simulation_service = _simulation_service(v2_owner_sessions, stored_rows)
    simulation_service.refused.add(ApiV2ReportKind.HOUSEHOLD)
    service = _service(runtime_sessions, v1_sessions, simulation_service)

    run = _migrate(service, stored_rows)

    skipped = _result(run, missing_parameter)
    assert skipped.outcome is RowOutcome.MISSING_PARAMETERS
    assert skipped.missing_parameters == (REMOVED_PARAMETER,)
    assert _result(run, unknown_region).failure_reason is FailureReason.UNKNOWN_REGION
    assert _result(run, refused).failure_reason is FailureReason.REPORT_REFUSED
    assert (
        _result(run, no_v1_report).failure_reason is FailureReason.V1_RECORD_NOT_FOUND
    )
    for row_id in (missing_parameter, unknown_region, refused, no_v1_report):
        assert _row(v2_owner_sessions, UserReportAssociation, row_id).report_id is None
    remaining = _remaining(run, SavedRecordKind.SAVED_REPORT)
    assert (remaining.missing_parameters, remaining.failed) == (1, 3)
    assert not run.closing_check.passed
    # Only the household report reached the simulation service.
    assert [item.kind for item in simulation_service.definitions] == [
        ApiV2ReportKind.HOUSEHOLD
    ]


# Dry runs and running again.


def _row_counts(owner_sessions: sessionmaker[Session]) -> dict[str, int]:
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


def test_a_dry_run_writes_nothing_and_predicts_the_real_run(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved_rows = [
        _save(
            v2_owner_sessions,
            UserPolicy,
            user_id=stored_rows.first_user,
            legacy_policy_id=legacy_policy_id,
        )
        for legacy_policy_id in (CTC_REFORM_WITH_ELASTICITY, ONLY_REMOVED_PARAMETER)
    ]
    saved_rows.append(
        _save(
            v2_owner_sessions,
            UserReportAssociation,
            user_id=stored_rows.first_user,
            legacy_report_id=ECONOMY_REPORT,
        )
    )
    saved_rows.append(
        _save(
            v2_owner_sessions,
            UserHouseholdAssociation,
            user_id=stored_rows.first_user,
            legacy_household_id=V1_HOUSEHOLD,
        )
    )
    simulation_service = _simulation_service(v2_owner_sessions, stored_rows)
    service = _service(runtime_sessions, v1_sessions, simulation_service)
    read_only_service = _service(
        _read_only(runtime_sessions), v1_sessions, simulation_service
    )
    before = _row_counts(v2_owner_sessions)

    dry_run = _migrate(read_only_service, stored_rows, apply=False)

    assert _row_counts(v2_owner_sessions) == before
    assert simulation_service.definitions == []
    assert _row(v2_owner_sessions, UserPolicy, saved_rows[0]).policy_id is None
    real_run = _migrate(service, stored_rows)
    assert [
        (result.row_id, result.outcome, result.missing_parameters)
        for result in dry_run.results
    ] == [
        (result.row_id, result.outcome, result.missing_parameters)
        for result in real_run.results
    ]
    assert dry_run.closing_check == real_run.closing_check


def test_a_second_run_finds_nothing_left_to_migrate(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    _save(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM,
    )
    _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=ECONOMY_REPORT,
    )
    simulation_service = _simulation_service(v2_owner_sessions, stored_rows)
    service = _service(runtime_sessions, v1_sessions, simulation_service)
    _migrate(service, stored_rows)

    second = _migrate(service, stored_rows)

    assert second.results == ()
    assert second.closing_check.passed
    assert len(simulation_service.definitions) == 1


def test_the_limit_leaves_rows_the_closing_check_counts(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    for legacy_policy_id in (CTC_REFORM, CTC_REFORM_WITH_ELASTICITY):
        _save(
            v2_owner_sessions,
            UserPolicy,
            user_id=stored_rows.first_user,
            legacy_policy_id=legacy_policy_id,
        )
    service = _service(
        runtime_sessions,
        v1_sessions,
        _simulation_service(v2_owner_sessions, stored_rows),
    )

    run = _migrate(service, stored_rows, limit=1)

    assert [result.outcome for result in run.results] == [RowOutcome.MIGRATED]
    assert _remaining(run, SavedRecordKind.SAVED_REFORM).not_attempted == 1
    assert not run.closing_check.passed


def test_a_run_of_some_kinds_leaves_the_others_alone(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved_reform = _save(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM,
    )
    saved_report = _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=ECONOMY_REPORT,
    )
    simulation_service = _simulation_service(v2_owner_sessions, stored_rows)
    service = _service(runtime_sessions, v1_sessions, simulation_service)

    run = _migrate(
        service,
        stored_rows,
        kinds=(SavedRecordKind.SAVED_REFORM, SavedRecordKind.SAVED_HOUSEHOLD),
    )

    assert [result.row_id for result in run.results] == [saved_reform]
    assert (
        _row(v2_owner_sessions, UserReportAssociation, saved_report).report_id is None
    )
    assert simulation_service.definitions == []
    assert [item.kind for item in run.closing_check.remaining] == [
        SavedRecordKind.SAVED_REFORM,
        SavedRecordKind.SAVED_HOUSEHOLD,
    ]
    assert run.closing_check.passed


# The sample comparison of migrated reports' results with API v1's.

RUN_VERSIONS = {"country_package_version": "2.2.2", "policyengine_version": "6.20.0"}


def _store_v1_result(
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


def test_the_sample_compares_a_migrated_report_s_run_with_v1_s_result(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    catalog = stored_rows.report_catalog
    assert catalog is not None
    with v2_owner_sessions.begin() as session:
        calculated = store_report(session, catalog)
        run_ids = store_report_run(
            session,
            catalog,
            calculated,
            RunSettings(versions=RUN_VERSIONS),
            result=us_economy_result(),
        )
        never_run = store_report(session, catalog)
        failed = store_report(session, catalog)
        store_report_run(
            session,
            catalog,
            failed,
            RunSettings(versions=RUN_VERSIONS, status="failed", error_message="x"),
        )
    for legacy_report_id, report_id in (
        (ECONOMY_REPORT, calculated.report_id),
        (MISSING_PARAMETER_REPORT, never_run.report_id),
        (UNKNOWN_REGION_REPORT, failed.report_id),
    ):
        _save(
            v2_owner_sessions,
            UserReportAssociation,
            user_id=stored_rows.first_user,
            legacy_report_id=legacy_report_id,
            report_id=report_id,
        )
    # A saved report holding only its API v2 report wasn't migrated.
    _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.second_user,
        report_id=calculated.report_id,
    )
    _store_v1_result(
        v1_sessions,
        ECONOMY_REPORT,
        budgetary_impact=-10.0e9,
        country_package_version="1.420.0",
    )
    simulation_service = _simulation_service(v2_owner_sessions, stored_rows)
    service = _service(runtime_sessions, v1_sessions, simulation_service)

    comparison = service.compare_sample(
        size=5,
        country_ids=("us",),
        user_ids=(stored_rows.first_user, stored_rows.second_user),
    )

    expected = us_economy_result()["budget"]["budgetary_impact"]
    (item,) = comparison.comparisons
    assert (item.legacy_report_id, item.report_id, item.report_run_id) == (
        ECONOMY_REPORT,
        calculated.report_id,
        run_ids.report_run_id,
    )
    assert (item.api_v1_budgetary_impact, item.api_v1_country_package_version) == (
        -10.0e9,
        "1.420.0",
    )
    assert item.api_v2_budgetary_impact == pytest.approx(expected)
    assert item.api_v2_country_package_version == "2.2.2"
    assert item.relative_difference == pytest.approx((expected + 10.0e9) / 10.0e9)
    assert simulation_service.definitions == []


def test_the_sample_takes_at_most_its_size(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    catalog = stored_rows.report_catalog
    assert catalog is not None
    for legacy_report_id in (ECONOMY_REPORT, HOUSEHOLD_REPORT):
        with v2_owner_sessions.begin() as session:
            report = store_report(session, catalog)
            store_report_run(
                session,
                catalog,
                report,
                RunSettings(versions=RUN_VERSIONS),
                result=us_economy_result(),
            )
        _save(
            v2_owner_sessions,
            UserReportAssociation,
            user_id=stored_rows.first_user,
            legacy_report_id=legacy_report_id,
            report_id=report.report_id,
        )
    service = _service(
        runtime_sessions,
        v1_sessions,
        _simulation_service(v2_owner_sessions, stored_rows),
    )

    comparison = service.compare_sample(
        size=1, country_ids=("us",), user_ids=(stored_rows.first_user,)
    )

    (item,) = comparison.comparisons
    # API v1 stored no result for this report.
    assert item.api_v1_budgetary_impact is None
    assert item.relative_difference is None


# Review round 1.


def test_a_saved_dynamic_that_cant_take_the_description_fails_its_row_alone(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    # A saved dynamic's description takes at most 10,000 characters, while a
    # saved reform's is unbounded.
    too_long = _save(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM_WITH_ELASTICITY,
        description="x" * 10_001,
    )
    later = _save(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.second_user,
        legacy_policy_id=CTC_REFORM,
    )
    service = _service(
        runtime_sessions,
        v1_sessions,
        _simulation_service(v2_owner_sessions, stored_rows),
    )

    dry_run = _migrate(service, stored_rows, apply=False)
    run = _migrate(service, stored_rows)

    for checked in (dry_run, run):
        result = _result(checked, too_long)
        assert (result.outcome, result.failure_reason) == (
            RowOutcome.FAILED,
            FailureReason.SAVED_DYNAMIC_NOT_VALID,
        )
    assert _result(run, later).outcome is RowOutcome.MIGRATED
    assert _row(v2_owner_sessions, UserPolicy, too_long).policy_id is None
    with v2_owner_sessions() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(UserDynamic)
                .where(col(UserDynamic.user_id) == stored_rows.first_user)
            )
            == 0
        )


def test_a_refused_report_is_asked_for_once_for_all_its_saved_reports(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved_rows = [
        _save(
            v2_owner_sessions,
            UserReportAssociation,
            user_id=user_id,
            legacy_report_id=HOUSEHOLD_REPORT,
        )
        for user_id in (stored_rows.first_user, stored_rows.second_user)
    ]
    simulation_service = _simulation_service(v2_owner_sessions, stored_rows)
    simulation_service.refused.add(ApiV2ReportKind.HOUSEHOLD)
    service = _service(runtime_sessions, v1_sessions, simulation_service)

    run = _migrate(service, stored_rows)

    assert len(simulation_service.definitions) == 1
    for row_id in saved_rows:
        assert _result(run, row_id).failure_reason is FailureReason.REPORT_REFUSED
        assert _row(v2_owner_sessions, UserReportAssociation, row_id).report_id is None


def test_an_unexpected_error_fails_its_row_and_the_run_goes_on(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    broken = _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=HOUSEHOLD_REPORT,
    )
    later = _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=ECONOMY_REPORT,
    )
    simulation_service = _simulation_service(v2_owner_sessions, stored_rows)
    simulation_service.broken.add(ApiV2ReportKind.HOUSEHOLD)
    service = _service(runtime_sessions, v1_sessions, simulation_service)

    run = _migrate(service, stored_rows)

    failed = _result(run, broken)
    assert (failed.outcome, failed.failure_reason) == (
        RowOutcome.FAILED,
        FailureReason.UNEXPECTED_ERROR,
    )
    assert failed.failure_detail is not None
    assert "RuntimeError" in failed.failure_detail
    assert _result(run, later).outcome is RowOutcome.MIGRATED
    assert not run.closing_check.passed


def test_the_second_mode_drops_missing_parameters_from_both_sides_of_a_report(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    reduced = _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=MISSING_PARAMETER_REPORT,
    )
    every_parameter_missing = _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=EVERY_PARAMETER_MISSING_REPORT,
    )
    baseline_missing = _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=BASELINE_MISSING_REPORT,
    )
    simulation_service = _simulation_service(v2_owner_sessions, stored_rows)
    service = _service(runtime_sessions, v1_sessions, simulation_service)

    run = _migrate(service, stored_rows, drop_missing_parameters=True)

    migrated = _result(run, reduced)
    assert (migrated.outcome, migrated.dropped_parameters) == (
        RowOutcome.MIGRATED,
        (REMOVED_PARAMETER,),
    )
    left = _result(run, every_parameter_missing)
    # Both sides' missing parameters are listed.
    assert (left.outcome, left.missing_parameters) == (
        RowOutcome.EVERY_PARAMETER_MISSING,
        (OTHER_REMOVED_PARAMETER, REMOVED_PARAMETER),
    )
    assert (
        _row(
            v2_owner_sessions, UserReportAssociation, every_parameter_missing
        ).report_id
        is None
    )
    baseline_result = _result(run, baseline_missing)
    assert (baseline_result.outcome, baseline_result.dropped_parameters) == (
        RowOutcome.MIGRATED,
        (REMOVED_PARAMETER,),
    )
    reduced_definition, baseline_definition = simulation_service.definitions
    assert reduced_definition.baseline == PolicySide(policy_id=None, dynamic_id=None)
    assert reduced_definition.reform is not None
    assert reduced_definition.reform.policy_id is not None
    assert _policy_values(v2_owner_sessions, reduced_definition.reform.policy_id) == {
        (EITC_RATE, 0.4)
    }
    # The kept part isn't a copy of the API v1 policy, so it gets no mapping.
    assert _mapping(v2_owner_sessions, CTC_REFORM_WITH_REMOVED_PARAMETER) is None
    ctc_mapping = _mapping(v2_owner_sessions, CTC_REFORM)
    assert ctc_mapping is not None
    assert baseline_definition.baseline == PolicySide(policy_id=None, dynamic_id=None)
    assert baseline_definition.reform == PolicySide(
        policy_id=ctc_mapping.policy_id, dynamic_id=None
    )


def test_a_saved_report_changed_while_its_report_is_found_is_left_alone(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = _save(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=ECONOMY_REPORT,
    )
    simulation_service = _simulation_service(v2_owner_sessions, stored_rows)

    def delete_the_saved_report() -> None:
        with v2_owner_sessions.begin() as session:
            session.execute(
                delete(UserReportAssociation).where(
                    col(UserReportAssociation.id) == saved
                )
            )

    simulation_service.while_answering = delete_the_saved_report
    service = _service(runtime_sessions, v1_sessions, simulation_service)

    run = _migrate(service, stored_rows)

    result = _result(run, saved)
    assert (result.outcome, result.failure_reason) == (
        RowOutcome.FAILED,
        FailureReason.ROW_CHANGED,
    )


def test_saved_reforms_of_one_api_v1_policy_share_its_copy(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved_rows = [
        _save(
            v2_owner_sessions,
            UserPolicy,
            user_id=user_id,
            legacy_policy_id=CTC_REFORM,
        )
        for user_id in (stored_rows.first_user, stored_rows.second_user)
    ]
    service = _service(
        runtime_sessions,
        v1_sessions,
        _simulation_service(v2_owner_sessions, stored_rows),
    )

    _migrate(service, stored_rows)

    mapping = _mapping(v2_owner_sessions, CTC_REFORM)
    assert mapping is not None
    assert {
        _row(v2_owner_sessions, UserPolicy, row_id).policy_id for row_id in saved_rows
    } == {mapping.policy_id}


def test_a_policy_mapped_from_another_source_fails_in_the_dry_run_too(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    assert stored_rows.report_catalog is not None
    with v2_owner_sessions.begin() as session:
        add_row(
            session,
            LegacyPolicyMapping,
            id=uuid4(),
            country_id="us",
            legacy_policy_id=CTC_REFORM,
            policy_id=stored_rows.report_catalog.policy_id,
            source_policy_hash="another-source-hash",
        )
    saved = _save(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM,
    )
    service = _service(
        runtime_sessions,
        v1_sessions,
        _simulation_service(v2_owner_sessions, stored_rows),
    )

    dry_run = _migrate(service, stored_rows, apply=False)
    run = _migrate(service, stored_rows)

    for checked in (dry_run, run):
        result = _result(checked, saved)
        assert (result.outcome, result.failure_reason) == (
            RowOutcome.FAILED,
            FailureReason.POLICY_NOT_COPYABLE,
        )
