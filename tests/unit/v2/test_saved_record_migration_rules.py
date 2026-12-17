"""The one-time migration's rules that need no database (D4 · 1).

They rebuild an API v1 report's definition from its API v1 rows, translate
an API v1 region into a catalog region code, keep only the parameters a
running catalog still has, build the API v2 report definition, and work out the closing
check and the command's JSON document.
"""

from __future__ import annotations

import json
from uuid import UUID

import pytest

from policyengine_api.data.v2.catalog.region_references import (
    load_region_references,
)
from policyengine_api.data.v2.models import BudgetSummary, UserReportAssociation
from policyengine_api.services.v2.policies.transformations import split_legacy_policy
from policyengine_api.services.v2.policies.types import LegacyPolicySnapshot
from policyengine_api.services.v2.saved_record_migration import (
    services as migration_services,
)
from policyengine_api.services.v2.saved_record_migration.transformations import (
    api_v2_report_definition,
    budget_window_size,
    closing_check,
    kept_policy_snapshot,
    migration_document,
    pending_saved_report,
    relative_difference,
    sample_comparison_document,
)
from policyengine_api.services.v2.saved_record_migration.types import (
    ApiV2ReportKind,
    FailureReason,
    MigratedReportRun,
    MigrationOptions,
    MigrationRun,
    PendingSavedRecord,
    PolicySide,
    ReportComparison,
    RowOutcome,
    SampleComparison,
    SavedRecordKind,
    SavedRecordResult,
    V1ReportDefinition,
    V1ReportKind,
    V1ReportRecord,
    V1SimulationRecord,
)
from policyengine_api.services.v2.saved_record_migration.validators import (
    SavedRecordMigrationRefusal,
    require_catalog_region_code,
    validate_v1_report,
)

US_CTC_AMOUNT = "gov.irs.credits.ctc.amount.base"
US_INCOME_ELASTICITY = "gov.simulation.labor_supply_responses.elasticities.income"
UK_INCOME_ELASTICITY = "gov.simulation.labour_supply_responses.income_elasticity"
UK_OLD_INCOME_ELASTICITY = "gov.simulation.labor_supply_responses.income_elasticity"
UK_PERSONAL_ALLOWANCE = "gov.hmrc.income_tax.allowances.personal_allowance.amount"
REMOVED_PARAMETER = "gov.simulation.reported_snap"
FIRST_ROW = UUID("00000000-0000-0000-0000-00000000d401")
SECOND_ROW = UUID("00000000-0000-0000-0000-00000000d402")
THIRD_ROW = UUID("00000000-0000-0000-0000-00000000d403")
FOURTH_ROW = UUID("00000000-0000-0000-0000-00000000d404")
POLICY_ID = UUID("00000000-0000-0000-0000-00000000d405")
DYNAMIC_ID = UUID("00000000-0000-0000-0000-00000000d406")
HOUSEHOLD_ID = UUID("00000000-0000-0000-0000-00000000d407")
REPORT_ID = UUID("00000000-0000-0000-0000-00000000d408")
REPORT_RUN_ID = UUID("00000000-0000-0000-0000-00000000d409")


def _report(
    *, year: str = "2026", simulation_2_id: int | None = 12, country_id: str = "us"
) -> V1ReportRecord:
    return V1ReportRecord(
        country_id=country_id,
        report_id=900,
        year=year,
        simulation_1_id=11,
        simulation_2_id=simulation_2_id,
    )


def _simulation(
    simulation_id: int,
    *,
    population_type: str = "geography",
    population_id: str = "state/ca",
    policy_id: int = 2,
    country_id: str = "us",
) -> V1SimulationRecord:
    return V1SimulationRecord(
        simulation_id=simulation_id,
        country_id=country_id,
        population_type=population_type,
        population_id=population_id,
        policy_id=policy_id,
    )


def _snapshot(country_id: str, policy_json: dict[str, object]) -> LegacyPolicySnapshot:
    return LegacyPolicySnapshot(
        country_id=country_id,
        legacy_policy_id=55,
        label="Saved reform",
        api_version="1.0.0",
        policy_json=policy_json,
        source_policy_hash="legacy-hash-55",
    )


def _result(
    row_id: UUID,
    outcome: RowOutcome,
    *,
    kind: SavedRecordKind = SavedRecordKind.SAVED_REFORM,
    **fields: object,
) -> SavedRecordResult:
    return SavedRecordResult(
        kind=kind,
        row_id=row_id,
        country_id="us",
        legacy_id=55,
        outcome=outcome,
        **fields,
    )


def _remaining(**rows_by_kind: set[UUID]) -> dict[SavedRecordKind, set[UUID]]:
    remaining = {kind: set() for kind in SavedRecordKind}
    remaining.update(
        {SavedRecordKind(kind): rows for kind, rows in rows_by_kind.items()}
    )
    return remaining


# An API v1 report's definition, from its report output and simulations.


def test_an_economy_comparison_compares_simulation_one_with_simulation_two() -> None:
    definition = validate_v1_report(
        _report(), _simulation(11, policy_id=2), _simulation(12, policy_id=77)
    )

    assert definition == V1ReportDefinition(
        country_id="us",
        legacy_report_id=900,
        kind=V1ReportKind.ECONOMY,
        year=2026,
        region="state/ca",
        legacy_household_id=None,
        baseline_policy_id=2,
        reform_policy_id=77,
    )


def test_a_single_economy_simulation_names_its_policy_on_both_sides() -> None:
    definition = validate_v1_report(
        _report(simulation_2_id=None), _simulation(11, policy_id=77), None
    )

    assert definition.kind is V1ReportKind.ECONOMY
    assert definition.baseline_policy_id == 77
    assert definition.reform_policy_id == 77


def test_a_household_comparison_names_the_household_and_both_policies() -> None:
    definition = validate_v1_report(
        _report(),
        _simulation(11, population_type="household", population_id="0501"),
        _simulation(12, population_type="household", population_id="501", policy_id=77),
    )

    assert definition.kind is V1ReportKind.HOUSEHOLD
    assert definition.legacy_household_id == 501
    assert definition.region is None
    assert (definition.baseline_policy_id, definition.reform_policy_id) == (2, 77)


def test_a_single_household_simulation_has_no_reform() -> None:
    definition = validate_v1_report(
        _report(simulation_2_id=None),
        _simulation(11, population_type="household", population_id="501"),
        None,
    )

    assert definition.reform_policy_id is None
    assert definition.baseline_policy_id == 2


@pytest.mark.parametrize(
    ("report", "simulation_1", "simulation_2"),
    [
        pytest.param(
            _report(),
            _simulation(11),
            _simulation(12, population_type="household", population_id="501"),
            id="population types differ",
        ),
        pytest.param(
            _report(),
            _simulation(11),
            _simulation(12, population_id="state/ny"),
            id="regions differ",
        ),
        pytest.param(
            _report(),
            _simulation(11, population_type="household", population_id="501"),
            _simulation(12, population_type="household", population_id="502"),
            id="households differ",
        ),
        pytest.param(
            _report(),
            _simulation(11, population_type="household", population_id="first"),
            _simulation(12, population_type="household", population_id="first"),
            id="household ID not a number",
        ),
        pytest.param(
            _report(simulation_2_id=None),
            _simulation(11, population_type="county"),
            None,
            id="unknown population type",
        ),
        pytest.param(
            _report(year="next year"),
            _simulation(11),
            _simulation(12),
            id="year not a number",
        ),
        pytest.param(
            _report(),
            _simulation(11, country_id="uk"),
            _simulation(12),
            id="simulation of another country",
        ),
        pytest.param(
            _report(simulation_2_id=None),
            _simulation(11),
            _simulation(12),
            id="a second simulation the report doesn't name",
        ),
        pytest.param(
            _report(),
            _simulation(11),
            None,
            id="the report's second simulation is missing",
        ),
    ],
)
def test_a_v1_report_that_cant_be_rebuilt_is_refused(
    report: V1ReportRecord,
    simulation_1: V1SimulationRecord,
    simulation_2: V1SimulationRecord | None,
) -> None:
    with pytest.raises(SavedRecordMigrationRefusal) as refusal:
        validate_v1_report(report, simulation_1, simulation_2)

    assert refusal.value.reason is FailureReason.V1_REPORT_UNREADABLE


# API v1 regions, as catalog region codes.


@pytest.mark.parametrize(
    ("country_id", "v1_region", "catalog_code"),
    [
        ("uk", "constituency/Aldershot", "constituency/E14001063"),
        ("uk", "constituency/aldershot", "constituency/E14001063"),
        ("uk", "constituency/E14001063", "constituency/E14001063"),
        ("uk", "local_authority/Hartlepool", "local_authority/E06000001"),
        ("uk", "country/wales", "country/wales"),
        ("uk", "country/Northern Ireland", "country/northern_ireland"),
        ("uk", "Wales", "country/wales"),
        ("uk", "uk", "uk"),
        ("uk", "", "uk"),
        ("us", "us", "us"),
        ("us", "state/ca", "state/ca"),
        ("us", "ca", "state/ca"),
        ("us", "CA", "state/ca"),
        ("us", "place/AK-03000", "place/AK-03000"),
        ("us", "congressional_district/AK-01", "congressional_district/AK-01"),
    ],
)
def test_a_v1_region_becomes_its_catalog_code(
    country_id: str, v1_region: str, catalog_code: str
) -> None:
    references = load_region_references(country_id)

    assert (
        require_catalog_region_code(country_id, v1_region, references) == catalog_code
    )


@pytest.mark.parametrize(
    ("country_id", "v1_region"),
    [("uk", "constituency/Nowhere"), ("us", "state/zz"), ("us", "county/06037")],
)
def test_a_v1_region_with_no_catalog_code_is_refused(
    country_id: str, v1_region: str
) -> None:
    with pytest.raises(SavedRecordMigrationRefusal) as refusal:
        require_catalog_region_code(
            country_id, v1_region, load_region_references(country_id)
        )

    assert refusal.value.reason is FailureReason.UNKNOWN_REGION
    assert v1_region in str(refusal.value)


# Keeping only the parameters the running catalog has.


def test_missing_parameters_are_left_out_and_the_rest_kept() -> None:
    snapshot = _snapshot(
        "us",
        {
            US_CTC_AMOUNT: {"2026-01-01.2100-12-31": 3000},
            US_INCOME_ELASTICITY: {"2026-01-01.2100-12-31": 0.1},
            REMOVED_PARAMETER: {"2026-01-01.2100-12-31": True},
        },
    )

    kept = kept_policy_snapshot(
        snapshot, split_legacy_policy(snapshot), missing=[REMOVED_PARAMETER]
    )

    assert kept.policy_json == {
        US_CTC_AMOUNT: {"2026-01-01.2100-12-31": 3000},
        US_INCOME_ELASTICITY: {"2026-01-01.2100-12-31": 0.1},
    }
    assert kept.model_dump(exclude={"policy_json"}) == snapshot.model_dump(
        exclude={"policy_json"}
    )


def test_kept_uk_parameters_take_their_current_spelling() -> None:
    snapshot = _snapshot(
        "uk",
        {
            UK_OLD_INCOME_ELASTICITY: {"2026-01-01.2100-12-31": 0.2},
            UK_PERSONAL_ALLOWANCE: {"2026-01-01.2100-12-31": 15000},
        },
    )

    kept = kept_policy_snapshot(
        snapshot, split_legacy_policy(snapshot), missing=[UK_PERSONAL_ALLOWANCE]
    )

    assert kept.policy_json == {UK_INCOME_ELASTICITY: {"2026-01-01.2100-12-31": 0.2}}


# The API v2 report definition.


def _v1_definition(
    kind: V1ReportKind = V1ReportKind.ECONOMY, *, reform_policy_id: int | None = 77
) -> V1ReportDefinition:
    return V1ReportDefinition(
        country_id="us",
        legacy_report_id=900,
        kind=kind,
        year=2026,
        region="state/ca" if kind is V1ReportKind.ECONOMY else None,
        legacy_household_id=501 if kind is V1ReportKind.HOUSEHOLD else None,
        baseline_policy_id=2,
        reform_policy_id=reform_policy_id,
    )


@pytest.mark.parametrize("budget_window_years", [None, 1])
def test_an_economy_report_without_a_window_is_an_economy_report(
    budget_window_years: int | None,
) -> None:
    reform = PolicySide(policy_id=POLICY_ID, dynamic_id=DYNAMIC_ID)

    definition = api_v2_report_definition(
        _v1_definition(),
        baseline=PolicySide(policy_id=None, dynamic_id=None),
        reform=reform,
        region_code="state/ca",
        household_id=None,
        budget_window_years=budget_window_years,
    )

    assert definition.kind is ApiV2ReportKind.ECONOMY
    assert definition.year == 2026
    assert definition.region_code == "state/ca"
    assert definition.budget_window_size is None
    assert definition.reform == reform
    assert definition.household_id is None


def test_a_saved_window_of_two_or_more_years_makes_a_budget_window() -> None:
    definition = api_v2_report_definition(
        _v1_definition(),
        baseline=PolicySide(policy_id=None, dynamic_id=None),
        reform=PolicySide(policy_id=POLICY_ID, dynamic_id=None),
        region_code="us",
        household_id=None,
        budget_window_years=10,
    )

    assert definition.kind is ApiV2ReportKind.BUDGET_WINDOW
    assert definition.budget_window_size == 10
    assert definition.year == 2026


def test_a_household_report_names_its_household_and_no_year_or_region() -> None:
    definition = api_v2_report_definition(
        _v1_definition(V1ReportKind.HOUSEHOLD, reform_policy_id=None),
        baseline=PolicySide(policy_id=POLICY_ID, dynamic_id=None),
        reform=None,
        region_code=None,
        household_id=HOUSEHOLD_ID,
        budget_window_years=None,
    )

    assert definition.kind is ApiV2ReportKind.HOUSEHOLD
    assert definition.household_id == HOUSEHOLD_ID
    assert definition.reform is None
    assert definition.year is None
    assert definition.region_code is None


# The closing check.


def test_rows_left_for_missing_parameters_or_listed_simulations_pass() -> None:
    check = closing_check(
        _remaining(
            saved_reform={FIRST_ROW, SECOND_ROW},
            saved_simulation={THIRD_ROW},
        ),
        [
            _result(FIRST_ROW, RowOutcome.MISSING_PARAMETERS),
            _result(SECOND_ROW, RowOutcome.EVERY_PARAMETER_MISSING),
            _result(
                THIRD_ROW,
                RowOutcome.NOT_MIGRATED,
                kind=SavedRecordKind.SAVED_SIMULATION,
            ),
        ],
    )

    assert check.passed
    by_kind = {remaining.kind: remaining for remaining in check.remaining}
    assert by_kind[SavedRecordKind.SAVED_REFORM].missing_parameters == 1
    assert by_kind[SavedRecordKind.SAVED_REFORM].every_parameter_missing == 1
    assert by_kind[SavedRecordKind.SAVED_SIMULATION].not_migrated == 1
    assert [remaining.kind for remaining in check.remaining] == list(SavedRecordKind)


def test_a_failed_row_fails_the_check() -> None:
    check = closing_check(
        _remaining(saved_report={FIRST_ROW}),
        [
            _result(
                FIRST_ROW,
                RowOutcome.FAILED,
                kind=SavedRecordKind.SAVED_REPORT,
                failure_reason=FailureReason.UNKNOWN_REGION,
            )
        ],
    )

    assert not check.passed
    by_kind = {remaining.kind: remaining for remaining in check.remaining}
    assert by_kind[SavedRecordKind.SAVED_REPORT].failed == 1


def test_a_remaining_row_the_run_didnt_reach_fails_the_check() -> None:
    check = closing_check(_remaining(saved_household={FOURTH_ROW}), [])

    assert not check.passed
    by_kind = {remaining.kind: remaining for remaining in check.remaining}
    assert by_kind[SavedRecordKind.SAVED_HOUSEHOLD].not_attempted == 1


def test_a_dry_run_does_not_count_rows_it_would_migrate() -> None:
    check = closing_check(
        _remaining(saved_reform={FIRST_ROW}),
        [_result(FIRST_ROW, RowOutcome.MIGRATED)],
    )

    assert check.passed
    assert all(
        (
            remaining.missing_parameters,
            remaining.every_parameter_missing,
            remaining.failed,
            remaining.not_attempted,
            remaining.not_migrated,
        )
        == (0, 0, 0, 0, 0)
        for remaining in check.remaining
    )


# The command's JSON document.


def test_the_document_lists_every_row_its_counts_and_the_check() -> None:
    results = (
        _result(
            FIRST_ROW,
            RowOutcome.MIGRATED,
            api_v2_id=POLICY_ID,
            saved_dynamic_id=DYNAMIC_ID,
            dropped_parameters=(REMOVED_PARAMETER,),
        ),
        _result(
            SECOND_ROW,
            RowOutcome.FAILED,
            kind=SavedRecordKind.SAVED_REPORT,
            failure_reason=FailureReason.REPORT_REFUSED,
            failure_detail="unknown_region",
        ),
    )
    run = MigrationRun(
        options=MigrationOptions(
            apply=True, drop_missing_parameters=True, country_ids=("us",), limit=5
        ),
        policyengine_version="6.20.0",
        results=results,
        closing_check=closing_check(_remaining(saved_report={SECOND_ROW}), results),
    )

    document = json.loads(json.dumps(migration_document(run)))

    assert document["mode"] == "migrate"
    assert document["drop_missing_parameters"] is True
    assert document["countries"] == ["us"]
    assert document["limit"] == 5
    assert document["policyengine_version"] == "6.20.0"
    assert document["counts"]["saved_reform"] == {"migrated": 1}
    assert document["counts"]["saved_report"] == {"failed": 1}
    assert document["rows"][0] == {
        "kind": "saved_reform",
        "row_id": str(FIRST_ROW),
        "country_id": "us",
        "legacy_id": 55,
        "outcome": "migrated",
        "api_v2_id": str(POLICY_ID),
        "saved_dynamic_id": str(DYNAMIC_ID),
        "missing_parameters": [],
        "dropped_parameters": [REMOVED_PARAMETER],
        "failure_reason": None,
        "failure_detail": None,
        "notes": [],
    }
    assert document["rows"][1]["failure_reason"] == "report_refused"
    assert document["closing_check"]["passed"] is False
    assert document["closing_check"]["remaining"]["saved_report"]["failed"] == 1


def test_a_dry_run_document_says_so() -> None:
    run = MigrationRun(
        options=MigrationOptions(apply=False),
        policyengine_version="6.20.0",
        results=(),
        closing_check=closing_check(_remaining(), ()),
    )

    document = migration_document(run)

    assert document["mode"] == "dry_run"
    assert document["countries"] == ["uk", "us"]
    assert document["limit"] is None
    assert document["rows"] == []


# The sample comparison of migrated reports' results with API v1's.


@pytest.mark.parametrize(
    ("v1_value", "api_v2_value", "difference"),
    [
        (-10.0e9, -10.4e9, -0.04),
        (2.0e9, 2.0e9, 0.0),
        (-5.0e9, 5.0e9, 2.0),
        (0.0, 1.0e9, None),
        (None, 1.0e9, None),
        (1.0e9, None, None),
    ],
)
def test_the_relative_difference_is_measured_from_v1_s_value(
    v1_value: float | None,
    api_v2_value: float | None,
    difference: float | None,
) -> None:
    measured = relative_difference(v1_value, api_v2_value)

    if difference is None:
        assert measured is None
    else:
        assert measured == pytest.approx(difference)


def test_the_comparison_document_lists_each_report_s_two_results() -> None:
    comparison = SampleComparison(
        size=5,
        country_ids=("us",),
        comparisons=(
            ReportComparison(
                country_id="us",
                legacy_report_id=900,
                report_id=FIRST_ROW,
                report_run_id=SECOND_ROW,
                api_v1_budgetary_impact=-10.0e9,
                api_v1_country_package_version="1.420.0",
                api_v2_budgetary_impact=-10.4e9,
                api_v2_country_package_version="2.2.2",
                relative_difference=-0.04,
            ),
        ),
    )

    document = json.loads(json.dumps(sample_comparison_document(comparison)))

    assert document == {
        "mode": "compare_sample",
        "sample_size": 5,
        "countries": ["us"],
        "reports": [
            {
                "country_id": "us",
                "legacy_report_id": 900,
                "report_id": str(FIRST_ROW),
                "report_run_id": str(SECOND_ROW),
                "api_v1_budgetary_impact": -10.0e9,
                "api_v1_country_package_version": "1.420.0",
                "api_v2_budgetary_impact": -10.4e9,
                "api_v2_country_package_version": "2.2.2",
                "relative_difference": -0.04,
                "note": None,
            }
        ],
    }


# A run of some kinds only (--kind).


def test_the_check_covers_only_the_kinds_the_run_took() -> None:
    check = closing_check(
        {
            SavedRecordKind.SAVED_REFORM: {FIRST_ROW},
            SavedRecordKind.SAVED_HOUSEHOLD: set(),
        },
        [_result(FIRST_ROW, RowOutcome.MIGRATED)],
    )

    assert [remaining.kind for remaining in check.remaining] == [
        SavedRecordKind.SAVED_REFORM,
        SavedRecordKind.SAVED_HOUSEHOLD,
    ]
    assert check.passed


def test_the_document_names_its_kinds_and_says_the_comparison_wasnt_run() -> None:
    kinds = (SavedRecordKind.SAVED_REFORM, SavedRecordKind.SAVED_HOUSEHOLD)
    run = MigrationRun(
        options=MigrationOptions(apply=True, kinds=kinds),
        policyengine_version="6.20.0",
        results=(),
        closing_check=closing_check({kind: set() for kind in kinds}, ()),
    )

    document = migration_document(run)

    assert document["kinds"] == ["saved_reform", "saved_household"]
    assert list(document["counts"]) == ["saved_reform", "saved_household"]
    assert list(document["closing_check"]["remaining"]) == [
        "saved_reform",
        "saved_household",
    ]
    assert document["sample_comparison"] == (
        "not run: run the command with --compare-sample N for it"
    )


@pytest.mark.parametrize(
    ("budget_window_years", "size"), [(None, None), (1, None), (2, 2), (10, 10)]
)
def test_only_a_window_of_two_years_or_more_is_a_budget_window(
    budget_window_years: int | None, size: int | None
) -> None:
    assert budget_window_size(budget_window_years) == size


def test_a_pending_saved_report_may_have_no_user() -> None:
    """A team report naming only an API v1 report output is moved like a user's.

    The move reads no user for a saved report, so a team report, which has
    none, is a pending record with no user.
    """
    team_report = UserReportAssociation(
        id=FIRST_ROW,
        user_id=None,
        created_by_client_id="tracker-client",
        country_id="us",
        legacy_report_id=615,
        name="HB 1 as introduced",
        description="Scored when the bill was introduced",
        budget_window_years=10,
    )

    assert pending_saved_report(team_report) == PendingSavedRecord(
        kind=SavedRecordKind.SAVED_REPORT,
        row_id=FIRST_ROW,
        user_id=None,
        country_id="us",
        legacy_id=615,
        name="HB 1 as introduced",
        description="Scored when the bill was introduced",
        budget_window_years=10,
    )


def test_a_us_run_stored_under_the_new_tax_row_gives_its_budgetary_impact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A US run's budgetary impact comes from its tax row under either name.

    A US report run's tax row is household_tax_and_federal_employer_payroll_tax
    once the simulation service writes it so, and household_tax before. The
    run's budget summary rows are read with no database.
    """
    figures = (
        ("household_tax_and_federal_employer_payroll_tax", "change", 1_500.0),
        ("household_benefits", "change", -500.0),
        ("household_state_income_tax", "change", 250.0),
        ("household_net_income", "baseline_total", 1.0e13),
        ("household_weight", "baseline_total", 1.3e8),
    )
    budget_rows = tuple(
        BudgetSummary(
            report_run_id=REPORT_RUN_ID,
            baseline_simulation_run_id=FIRST_ROW,
            reform_simulation_run_id=SECOND_ROW,
            variable_name=variable_name,
            entity="household",
            **{column: value},
        )
        for variable_name, column, value in figures
    )

    def read_the_runs_budget_rows(
        session: object, report_run_id: UUID
    ) -> tuple[BudgetSummary, ...]:
        assert report_run_id == REPORT_RUN_ID
        return budget_rows

    monkeypatch.setattr(
        migration_services, "read_budget_summary_rows", read_the_runs_budget_rows
    )
    run = MigratedReportRun(
        country_id="us",
        legacy_report_id=900,
        report_id=REPORT_ID,
        report_run_id=REPORT_RUN_ID,
        country_package_version="1.0.0",
    )

    assert migration_services.V2SavedRecordMigrationService._run_budgetary_impact(
        object(), run
    ) == (2_000.0, None)
