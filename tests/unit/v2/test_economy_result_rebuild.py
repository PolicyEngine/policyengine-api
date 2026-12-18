"""Rebuild report runs' economy results from the rows the simulation service stores.

Most results are stored through a port of the simulation service's writer
(``tests.fixtures.economy_results``), so a rebuild that matches the result
reverses that writer. ``economy_result_rows_golden.json`` holds what the
writer itself stored at a named commit
(``scripts/generate_economy_result_golden.py``), so a rebuild that matches it
reverses the real writer, and a change in the writer fails once the file is
generated again. ``economy_result_rows_golden_uk_household_names.json`` holds
what an earlier commit of the writer stored for a UK report, whose tax and
benefit rows are ``household_tax`` and ``household_benefits`` as in every UK
report stored before PolicyEngine/policyengine-sim-api#1171; the script
doesn't generate it again. The cliff columns that earlier writer stored on
its report run, which revision 4e30076d4b9f drops, are left out: a result's
cliff impact comes from its two simulation runs' cliff calculations, so the
golden rows rebuild their results without one, whatever those columns held.
"""

from __future__ import annotations

import json
from dataclasses import fields, replace
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from policyengine_api.data.v2.models import (
    BudgetSummary,
    CliffImpact,
    CongressionalDistrictImpact,
    ConstituencyImpact,
    DecileImpact,
    Inequality,
    IntraDecileImpact,
    LaborSupplyDecileResponse,
    LaborSupplyResponse,
    LocalAuthorityImpact,
    Poverty,
    ProgramStatistics,
    SimulationStatus,
    WithheldAreaCode,
)
from policyengine_api.services.v2.stored_reports.economy_results import (
    transformations as result_transformations,
)
from policyengine_api.services.v2.stored_reports.economy_results.types import (
    EconomyResultRows,
    EconomyResultUnreadableError,
    ReportRunCliffRows,
    ReportRunResultColumns,
)
from policyengine_api.spm import SPMComparisonProvenance
from tests.fixtures.economy_results import (
    RunIds,
    economy_result_rows,
    uk_economy_result,
    uk_local_area_economy_result,
    us_economy_result,
)

FIXTURES = Path(__file__).parents[2] / "fixtures"
GOLDEN = json.loads((FIXTURES / "economy_result_rows_golden.json").read_text())
GOLDEN_UK_HOUSEHOLD_NAMES = json.loads(
    (FIXTURES / "economy_result_rows_golden_uk_household_names.json").read_text()
)
# Every golden case, with the file it comes from and a test ID that tells the
# two files' UK cases apart.
GOLDEN_CASES = [
    *(pytest.param(GOLDEN, case, id=case["name"]) for case in GOLDEN["cases"]),
    *(
        pytest.param(
            GOLDEN_UK_HOUSEHOLD_NAMES, case, id=f"{case['name']}-household-names"
        )
        for case in GOLDEN_UK_HOUSEHOLD_NAMES["cases"]
    ),
]

TABLE_MODELS = {
    "budget_summary": BudgetSummary,
    "program_statistics": ProgramStatistics,
    "decile_impacts": DecileImpact,
    "intra_decile_impacts": IntraDecileImpact,
    "poverty": Poverty,
    "inequality": Inequality,
    "labor_supply_responses": LaborSupplyResponse,
    "labor_supply_decile_responses": LaborSupplyDecileResponse,
    "congressional_district_impacts": CongressionalDistrictImpact,
    "constituency_impacts": ConstituencyImpact,
    "local_authority_impacts": LocalAuthorityImpact,
    "withheld_area_codes": WithheldAreaCode,
    "cliff_impacts": CliffImpact,
}
# The cliff columns report runs held when the UK household-names rows were
# recorded.
REPORT_RUN_CLIFF_COLUMNS = (
    "baseline_cliff_gap",
    "baseline_cliff_share",
    "reform_cliff_gap",
    "reform_cliff_share",
)
NO_CLIFF_CALCULATIONS = ReportRunCliffRows(baseline=None, reform=None)


def side_calculations(
    calculations: tuple[CliffImpact, ...], run_ids: RunIds
) -> ReportRunCliffRows:
    """Return each side's cliff calculation among ``calculations``, or none."""
    by_run = {
        calculation.simulation_run_id: calculation for calculation in calculations
    }
    return ReportRunCliffRows(
        baseline=by_run.get(run_ids.baseline_simulation_run_id),
        reform=by_run.get(run_ids.reform_simulation_run_id),
    )


def table_row(table: str, row: dict[str, Any]) -> Any:
    """Load one stored row as its table's model, with a new ID.

    A cliff calculation's status is loaded as the enum a database read gives.
    """
    if "status" in row:
        row = {**row, "status": SimulationStatus(row["status"])}
    return TABLE_MODELS[table](id=uuid4(), **row)


def stored_rows(
    output: dict[str, Any],
    *,
    country: str,
    reverse_rows: bool = False,
    on_local_area_dataset: bool = False,
) -> EconomyResultRows:
    """Store ``output`` as ``economy_result_rows`` does; load its table models.

    With ``reverse_rows``, each table's rows come back in reverse order, as a
    query without an order may return them. With ``on_local_area_dataset``,
    the rows are a local-area report's, read with its withheld area codes;
    otherwise those are not read, as for every other report.
    """
    run_ids = RunIds(
        report_run_id=uuid4(),
        baseline_simulation_run_id=uuid4(),
        reform_simulation_run_id=uuid4(),
    )
    stored = economy_result_rows(output, run_ids=run_ids, country=country)
    tables: dict[str, tuple[Any, ...]] = {}
    for table, rows in stored.rows.items():
        loaded = [table_row(table, row) for row in rows]
        if reverse_rows:
            loaded.reverse()
        tables[table] = tuple(loaded)
    withheld_area_codes = tables.pop("withheld_area_codes")
    cliff_calculations = side_calculations(tables.pop("cliff_impacts"), run_ids)
    local_area_rows: dict[str, Any] = (
        {"on_local_area_dataset": True, "withheld_area_codes": withheld_area_codes}
        if on_local_area_dataset
        else {}
    )
    return EconomyResultRows(
        country_id=country,
        report_run=ReportRunResultColumns(
            country_package_version=output["model_version"],
            **stored.report_run_columns,
        ),
        baseline_simulation_run_id=run_ids.baseline_simulation_run_id,
        reform_simulation_run_id=run_ids.reform_simulation_run_id,
        cliff_calculations=cliff_calculations,
        **tables,
        **local_area_rows,
    )


def as_json(value: Any) -> Any:
    """Return ``value`` as the simulation service serves it: through JSON."""
    return json.loads(json.dumps(value))


def golden_rows(golden_file: dict[str, Any], case: dict[str, Any]) -> EconomyResultRows:
    """Load one golden case's stored rows as the database connectors read them.

    The case's run IDs are its file's. Run IDs come back as UUIDs and each
    row gets a new ID, as the writer draws them. The report run's cliff
    columns are left out, and neither side has a cliff calculation.
    """
    run_ids = {key: UUID(value) for key, value in golden_file["run_ids"].items()}

    def loaded(table: str, row: dict[str, Any]) -> Any:
        return TABLE_MODELS[table](
            id=uuid4(),
            **{
                column: UUID(value) if column.endswith("run_id") else value
                for column, value in row.items()
            },
        )

    return EconomyResultRows(
        country_id=case["country"],
        report_run=ReportRunResultColumns(
            country_package_version=case["output"]["model_version"],
            **{
                column: value
                for column, value in case["report_run_columns"].items()
                if column not in REPORT_RUN_CLIFF_COLUMNS
            },
        ),
        baseline_simulation_run_id=run_ids["baseline_simulation_run_id"],
        reform_simulation_run_id=run_ids["reform_simulation_run_id"],
        cliff_calculations=NO_CLIFF_CALCULATIONS,
        **{
            table: tuple(loaded(table, row) for row in rows)
            for table, rows in case["rows"].items()
        },
    )


@pytest.mark.parametrize(("golden_file", "case"), GOLDEN_CASES)
def test_rows_the_simulation_services_own_writer_stored_rebuild_its_result(
    golden_file: dict[str, Any], case: dict[str, Any]
) -> None:
    rebuilt = result_transformations.economy_result(golden_rows(golden_file, case))

    assert rebuilt.model_dump(mode="json", by_alias=True) == {
        **case["output"],
        "cliff_impact": None,
    }


def test_the_report_runs_result_columns_hold_none_of_its_cliff_columns() -> None:
    """A report run's cliffs are its simulation runs'; its own columns are not read."""
    column_names = {column.name for column in fields(ReportRunResultColumns)}

    assert column_names.isdisjoint(REPORT_RUN_CLIFF_COLUMNS)


def test_the_golden_rows_cover_the_shapes_the_fixtures_alone_do_not() -> None:
    cases = {case["name"]: case for case in GOLDEN["cases"]}
    variant = cases["us-labour-supply-deciles-and-at-large-districts"]["rows"]

    assert GOLDEN["writer"]["repository"] == "PolicyEngine/policyengine-sim-api"
    assert {"us", "uk"} <= cases.keys()
    assert {-1, 0} <= {
        row["decile"] for row in variant["labor_supply_decile_responses"]
    }
    # DC (11) and Wyoming (56) each have one at-large district, stored as 0.
    assert {(11, 0), (56, 0)} <= {
        (row["state_fips"], row["district_number"])
        for row in variant["congressional_district_impacts"]
    }
    assert cases["us-negative-budget"]["output"]["budget"]["budgetary_impact"] < 0


def test_a_stored_spm_receipt_is_read_as_the_public_apis_comparison_type() -> None:
    rebuilt = result_transformations.economy_result(
        stored_rows(us_economy_result(), country="us")
    )

    assert isinstance(rebuilt.spm_provenance, SPMComparisonProvenance)
    assert rebuilt.spm_provenance.baseline.receipt.runtime_versions.policyengine_us == (
        "1.0.0"
    )


def test_a_stored_spm_receipt_of_another_shape_makes_the_result_unreadable() -> None:
    rows = stored_rows(us_economy_result(), country="us")
    receipt = as_json(rows.report_run.spm_provenance)
    receipt["reform"]["receipt"]["scenario"] = "another_scenario"
    rows = replace(rows, report_run=replace(rows.report_run, spm_provenance=receipt))

    with pytest.raises(EconomyResultUnreadableError, match="SPM"):
        result_transformations.economy_result(rows)


@pytest.mark.parametrize(
    ("country", "output"),
    [
        ("us", us_economy_result()),
        ("uk", uk_economy_result()),
    ],
    ids=["us", "uk"],
)
def test_result_rows_rebuild_the_result_the_simulation_service_stored(
    country: str, output: dict[str, Any]
) -> None:
    rebuilt = result_transformations.economy_result(
        stored_rows(output, country=country)
    )

    # The SPM receipts name their runtime packages, as the Public API serves them.
    assert rebuilt.model_dump(mode="json", by_alias=True) == as_json(output)


@pytest.mark.parametrize(
    ("country", "output"),
    [
        ("us", us_economy_result()),
        ("uk", uk_economy_result()),
    ],
    ids=["us", "uk"],
)
def test_result_rows_in_any_order_rebuild_the_same_result(
    country: str, output: dict[str, Any]
) -> None:
    rebuilt = result_transformations.economy_result(
        stored_rows(output, country=country, reverse_rows=True)
    )

    # The SPM receipts name their runtime packages, as the Public API serves them.
    assert rebuilt.model_dump(mode="json", by_alias=True) == as_json(output)


def test_rebuilt_result_lists_its_parts_in_the_simulation_service_order() -> None:
    rebuilt = result_transformations.economy_result(
        stored_rows(us_economy_result(), country="us")
    )

    assert list(rebuilt.model_dump(mode="json")) == list(us_economy_result())


def test_relative_decile_changes_are_fractions_of_the_stored_percentages() -> None:
    output = us_economy_result()
    output["decile"]["relative"]["3"] = 0.07
    rebuilt = result_transformations.economy_result(stored_rows(output, country="us"))

    assert rebuilt.decile.relative["3"] == pytest.approx(0.07)


def test_a_uk_result_without_a_state_income_tax_row_reports_none_collected() -> None:
    rows = stored_rows(uk_economy_result(), country="uk")

    assert "household_state_income_tax" not in {
        row.variable_name for row in rows.budget_summary
    }
    assert (
        result_transformations.economy_result(rows).budget.state_tax_revenue_impact
        == 0.0
    )


# A UK report's tax and benefit rows, by the names the simulation service gave
# them before PolicyEngine/policyengine-sim-api#1171.
EARLIER_UK_BUDGET_NAMES = {
    "gov_tax": "household_tax",
    "gov_spending": "household_benefits",
}


def _renamed_uk_budget_rows(rows: EconomyResultRows) -> tuple[Any, ...]:
    """Return a UK report's tax and benefit rows by their earlier names."""
    return tuple(
        row.model_copy(
            update={"variable_name": EARLIER_UK_BUDGET_NAMES[row.variable_name]}
        )
        for row in rows.budget_summary
        if row.variable_name in EARLIER_UK_BUDGET_NAMES
    )


def test_a_uk_result_reads_its_tax_and_benefits_from_the_government_accounts() -> None:
    output = uk_economy_result()
    rows = stored_rows(output, country="uk")

    stored_names = {row.variable_name for row in rows.budget_summary}
    assert {"gov_tax", "gov_spending"} <= stored_names
    assert not {"household_tax", "household_benefits"} & stored_names
    budget = result_transformations.economy_result(rows).budget
    assert budget.model_dump(mode="json") == output["budget"]


def test_a_uk_result_stored_before_the_rename_reads_its_household_rows() -> None:
    output = uk_economy_result()
    rows = stored_rows(output, country="uk")
    earlier = replace(
        rows,
        budget_summary=(
            *(
                row
                for row in rows.budget_summary
                if row.variable_name not in EARLIER_UK_BUDGET_NAMES
            ),
            *_renamed_uk_budget_rows(rows),
        ),
    )

    budget = result_transformations.economy_result(earlier).budget
    assert budget.model_dump(mode="json") == output["budget"]


def test_a_uk_result_holding_both_namings_reads_the_government_accounts() -> None:
    output = uk_economy_result()
    rows = stored_rows(output, country="uk")
    household_rows = tuple(
        row.model_copy(update={"change": row.change + 1_000.0})
        for row in _renamed_uk_budget_rows(rows)
    )
    both = replace(rows, budget_summary=(*rows.budget_summary, *household_rows))

    budget = result_transformations.economy_result(both).budget
    assert budget.model_dump(mode="json") == output["budget"]


def test_a_uk_result_without_its_tax_row_is_unreadable_and_names_gov_tax() -> None:
    rows = _without(
        stored_rows(uk_economy_result(), country="uk"),
        "budget_summary",
        lambda row: row.variable_name != "gov_tax",
    )

    with pytest.raises(EconomyResultUnreadableError, match="no gov_tax row"):
        result_transformations.economy_result(rows)


# A US report's tax row: the household's taxes and the three federal employer
# payroll taxes, and, in a report stored before the simulation service named
# it so, the household's taxes alone.
US_TAX_ROW = "household_tax_and_federal_employer_payroll_tax"
EARLIER_US_TAX_ROW = "household_tax"


def _with_us_tax_rows(
    rows: EconomyResultRows, changes_by_name: dict[str, float]
) -> EconomyResultRows:
    """Return a US report's rows with its tax row stored once per name, with its change.

    The report's own tax row, by either name, is replaced.
    """
    tax_row = next(
        row
        for row in rows.budget_summary
        if row.variable_name in {US_TAX_ROW, EARLIER_US_TAX_ROW}
    )
    return replace(
        rows,
        budget_summary=(
            *(
                row
                for row in rows.budget_summary
                if row.variable_name not in {US_TAX_ROW, EARLIER_US_TAX_ROW}
            ),
            *(
                tax_row.model_copy(update={"variable_name": name, "change": change})
                for name, change in changes_by_name.items()
            ),
        ),
    )


def test_a_us_result_reads_its_tax_from_the_row_counting_employer_payroll_tax() -> None:
    output = us_economy_result()
    rows = stored_rows(output, country="us")

    stored_names = {row.variable_name for row in rows.budget_summary}
    assert US_TAX_ROW in stored_names
    assert EARLIER_US_TAX_ROW not in stored_names
    budget = result_transformations.economy_result(rows).budget
    assert budget.model_dump(mode="json") == output["budget"]


def test_a_us_result_stored_before_the_rename_reads_household_tax() -> None:
    output = us_economy_result()
    earlier = _with_us_tax_rows(
        stored_rows(output, country="us"),
        {EARLIER_US_TAX_ROW: output["budget"]["tax_revenue_impact"]},
    )

    budget = result_transformations.economy_result(earlier).budget
    assert budget.model_dump(mode="json") == output["budget"]


def test_a_us_result_holding_both_namings_reads_the_new_row() -> None:
    output = us_economy_result()
    tax = output["budget"]["tax_revenue_impact"]
    both = _with_us_tax_rows(
        stored_rows(output, country="us"),
        {US_TAX_ROW: tax, EARLIER_US_TAX_ROW: tax + 1_000.0},
    )

    budget = result_transformations.economy_result(both).budget
    assert budget.model_dump(mode="json") == output["budget"]


def test_a_us_result_without_its_tax_row_is_unreadable_and_names_the_new_row() -> None:
    rows = _with_us_tax_rows(stored_rows(us_economy_result(), country="us"), {})

    with pytest.raises(EconomyResultUnreadableError, match=f"no {US_TAX_ROW} row"):
        result_transformations.economy_result(rows)


def test_an_intra_decile_breakdown_without_rows_has_empty_categories() -> None:
    rows = stored_rows(us_economy_result(), country="us")
    rows = replace(
        rows,
        intra_decile_impacts=tuple(
            row for row in rows.intra_decile_impacts if row.decile_type != "income"
        ),
    )

    intra_decile = result_transformations.economy_result(rows).intra_decile

    assert set(intra_decile.deciles) == {
        "Lose more than 5%",
        "Lose less than 5%",
        "No change",
        "Gain less than 5%",
        "Gain more than 5%",
    }
    assert all(values == [] for values in intra_decile.deciles.values())
    assert all(share == 0.0 for share in intra_decile.all.values())


def _without(rows: EconomyResultRows, table: str, keep: Any) -> EconomyResultRows:
    return replace(
        rows, **{table: tuple(row for row in getattr(rows, table) if keep(row))}
    )


@pytest.mark.parametrize(
    ("table", "keep", "missing"),
    [
        (
            "budget_summary",
            lambda row: row.variable_name != US_TAX_ROW,
            f"the budget summary has no {US_TAX_ROW} row",
        ),
        (
            "budget_summary",
            lambda row: row.variable_name != "household_state_income_tax",
            "household_state_income_tax",
        ),
        (
            "poverty",
            lambda row: (
                not (row.poverty_type == "spm_deep" and row.filter_group == "senior")
            ),
            "spm_deep",
        ),
        ("inequality", lambda row: False, "inequality"),
        ("decile_impacts", lambda row: row.decile_variable is not None, "decile"),
    ],
    ids=[
        "tax",
        "us-state-income-tax",
        "deep-poverty-of-seniors",
        "inequality",
        "income-deciles",
    ],
)
def test_a_result_without_a_part_every_result_has_is_unreadable(
    table: str, keep: Any, missing: str
) -> None:
    rows = _without(
        stored_rows(us_economy_result(), country="us"),
        table,
        keep,
    )

    with pytest.raises(EconomyResultUnreadableError, match=missing):
        result_transformations.economy_result(rows)


def test_a_result_without_its_data_version_is_unreadable() -> None:
    rows = stored_rows(us_economy_result(), country="us")
    rows = replace(rows, report_run=replace(rows.report_run, data_version=None))

    with pytest.raises(EconomyResultUnreadableError, match="data version"):
        result_transformations.economy_result(rows)


def test_a_null_stored_figure_makes_the_result_unreadable() -> None:
    rows = stored_rows(us_economy_result(), country="us")
    inequality = rows.inequality[0]
    inequality.gini = None

    with pytest.raises(EconomyResultUnreadableError, match="gini"):
        result_transformations.economy_result(rows)


def test_a_district_of_an_unknown_state_makes_the_result_unreadable() -> None:
    rows = stored_rows(us_economy_result(), country="us")
    district = rows.congressional_district_impacts[0]
    district.state_fips = 3

    with pytest.raises(EconomyResultUnreadableError, match="FIPS"):
        result_transformations.economy_result(rows)


def test_a_country_without_poverty_measures_is_unreadable() -> None:
    rows = replace(
        stored_rows(us_economy_result(), country="us"),
        country_id="ca",
    )

    with pytest.raises(EconomyResultUnreadableError, match="'ca'"):
        result_transformations.economy_result(rows)


@pytest.mark.parametrize("row_order", ["as-stored", "reversed"])
def test_a_local_area_reports_rows_rebuild_its_areas_and_sorted_withheld_codes(
    row_order: str,
) -> None:
    output = uk_local_area_economy_result()

    rebuilt = result_transformations.economy_result(
        stored_rows(
            output,
            country="uk",
            reverse_rows=row_order == "reversed",
            on_local_area_dataset=True,
        )
    )

    assert rebuilt.model_dump(mode="json", by_alias=True) == as_json(output)


def test_a_local_area_report_with_every_area_of_a_level_withheld_reads_it_empty() -> (
    None
):
    output = {
        **uk_local_area_economy_result(),
        "constituency_impact": [],
        "constituency_withheld_codes": ["E14001063", "W07000081"],
        "local_authority_withheld_codes": [],
    }

    rebuilt = result_transformations.economy_result(
        stored_rows(output, country="uk", on_local_area_dataset=True)
    )

    # The run calculated both levels, so a level with no published area is
    # empty rather than missing, and one with none withheld lists none.
    assert rebuilt.constituency_impact == []
    assert rebuilt.constituency_withheld_codes == ["E14001063", "W07000081"]
    assert rebuilt.local_authority_withheld_codes == []
    assert rebuilt.model_dump(mode="json", by_alias=True) == as_json(output)


def test_another_reports_result_reports_no_withheld_codes() -> None:
    rebuilt = result_transformations.economy_result(
        stored_rows(uk_economy_result(), country="uk")
    )

    assert rebuilt.constituency_withheld_codes is None
    assert rebuilt.local_authority_withheld_codes is None
    # As the simulation service's result, it leaves the two lists out.
    dumped = rebuilt.model_dump(mode="json", by_alias=True)
    assert "constituency_withheld_codes" not in dumped
    assert "local_authority_withheld_codes" not in dumped
