"""Each catalog version's parameter tree, derived as rows of direct children."""

from __future__ import annotations

from uuid import uuid4

from policyengine_api.data.v2.catalog import parameter_tree
from policyengine_api.data.v2.catalog.parameter_tree import (
    ParameterTreeChildRow,
    TreeNodeSource,
    TreeParameterSource,
    build_parameter_tree,
    enum_labels_by_value,
    generated_label,
    is_dynamic_settable,
    is_dynamic_settable_parameter,
    is_reform_changeable_parameter,
    parent_path,
)


def _parameter(
    name: str,
    *,
    label: str | None = None,
    economy: bool | None = True,
    household: bool | None = True,
) -> TreeParameterSource:
    return TreeParameterSource(
        id=uuid4(),
        name=name,
        label=label,
        economy=economy,
        household=household,
    )


def _rows_by_path(
    rows: tuple[ParameterTreeChildRow, ...],
) -> dict[str, ParameterTreeChildRow]:
    paths = [row.path for row in rows]
    assert len(paths) == len(set(paths)), "each path appears once"
    return {row.path: row for row in rows}


def _children(
    rows: tuple[ParameterTreeChildRow, ...], parent: str
) -> list[ParameterTreeChildRow]:
    return sorted(
        (row for row in rows if row.parent_path == parent),
        key=lambda row: row.position,
    )


def _reform_children(
    rows: tuple[ParameterTreeChildRow, ...], parent: str
) -> list[ParameterTreeChildRow]:
    visible = [
        row for row in rows if row.parent_path == parent and row.reform_changeable
    ]
    positions = [row.reform_position for row in visible]
    assert None not in positions
    assert sorted(positions) == list(range(len(visible)))
    return sorted(visible, key=lambda row: row.reform_position or 0)


UK_RATES = "gov.hmrc.income_tax.rates"


def _uk_income_tax_tree() -> tuple[ParameterTreeChildRow, ...]:
    """UK income tax: a schedule with a stored node row and one without."""
    nodes = [
        TreeNodeSource(name="gov", label=None),
        TreeNodeSource(name="gov.hmrc", label="HMRC"),
        TreeNodeSource(name="gov.hmrc.income_tax", label="Income Tax"),
        TreeNodeSource(name=UK_RATES, label="Income Tax rates"),
        TreeNodeSource(name=f"{UK_RATES}.uk", label="Income Tax main rates"),
        TreeNodeSource(name=f"{UK_RATES}.property", label=None),
    ]
    parameters = [
        _parameter(f"{UK_RATES}.uk[0].rate", label="Basic rate"),
        _parameter(f"{UK_RATES}.uk[0].threshold", label="Basic rate threshold"),
        _parameter(f"{UK_RATES}.uk[1].rate", label="Higher rate"),
        _parameter(f"{UK_RATES}.uk[1].threshold", label="Higher rate threshold"),
        _parameter(f"{UK_RATES}.dividends[0].rate"),
        _parameter(f"{UK_RATES}.dividends[0].threshold"),
        _parameter(f"{UK_RATES}.property.allowance", label="Property allowance"),
    ]
    return build_parameter_tree(nodes=nodes, parameters=parameters)


def test_parent_path_treats_a_bracket_as_a_child_of_its_schedule() -> None:
    assert parent_path("gov") == ""
    assert parent_path("gov.hmrc") == "gov"
    assert parent_path(f"{UK_RATES}.uk") == UK_RATES
    assert parent_path(f"{UK_RATES}.uk[0]") == f"{UK_RATES}.uk"
    assert parent_path(f"{UK_RATES}.uk[0].rate") == f"{UK_RATES}.uk[0]"


def test_generated_labels_follow_the_last_part_of_the_name() -> None:
    assert generated_label(f"{UK_RATES}.dividends") == "Dividends"
    assert generated_label("gov.example.non_primary_residence") == (
        "Non primary residence"
    )
    assert generated_label(f"{UK_RATES}.uk[0].rate") == "Rate"


def test_uk_schedules_nest_their_brackets_under_one_node() -> None:
    rows = _uk_income_tax_tree()
    by_path = _rows_by_path(rows)

    rates_children = _children(rows, UK_RATES)
    assert [row.path for row in rates_children] == [
        f"{UK_RATES}.dividends",
        f"{UK_RATES}.property",
        f"{UK_RATES}.uk",
    ]
    assert all(row.child_type == "node" for row in rates_children)

    stored_schedule = by_path[f"{UK_RATES}.uk"]
    assert stored_schedule.label == "Income Tax main rates"
    assert stored_schedule.child_count == 2
    assert [row.path for row in _children(rows, f"{UK_RATES}.uk")] == [
        f"{UK_RATES}.uk[0]",
        f"{UK_RATES}.uk[1]",
    ]
    assert [row.label for row in _children(rows, f"{UK_RATES}.uk")] == [
        "Bracket 1",
        "Bracket 2",
    ]

    unstored_schedule = by_path[f"{UK_RATES}.dividends"]
    assert unstored_schedule.label == "Dividends"
    assert unstored_schedule.child_type == "node"
    assert unstored_schedule.child_count == 1

    first_bracket = by_path[f"{UK_RATES}.uk[0]"]
    assert first_bracket.child_type == "node"
    assert first_bracket.child_count == 2
    assert [
        (row.path, row.label, row.child_type)
        for row in _children(rows, f"{UK_RATES}.uk[0]")
    ] == [
        (f"{UK_RATES}.uk[0].rate", "Basic rate", "parameter"),
        (f"{UK_RATES}.uk[0].threshold", "Basic rate threshold", "parameter"),
    ]


def test_us_schedule_brackets_are_ordered_by_number_not_by_text() -> None:
    schedule = "gov.aca.age_curves.al"
    parameters = [
        _parameter(f"{schedule}[{index}].{part}")
        for index in (0, 1, 2, 10, 11)
        for part in ("amount", "threshold")
    ]
    nodes = [TreeNodeSource(name=schedule, label="ACA premium age curve factors - AL")]

    rows = build_parameter_tree(nodes=nodes, parameters=parameters)
    brackets = _children(rows, schedule)

    assert [row.path for row in brackets] == [
        f"{schedule}[0]",
        f"{schedule}[1]",
        f"{schedule}[2]",
        f"{schedule}[10]",
        f"{schedule}[11]",
    ]
    assert [row.label for row in brackets] == [
        "Bracket 1",
        "Bracket 2",
        "Bracket 3",
        "Bracket 11",
        "Bracket 12",
    ]
    assert [row.path for row in _reform_children(rows, schedule)] == [
        row.path for row in brackets
    ]
    assert _rows_by_path(rows)[schedule].label == "ACA premium age curve factors - AL"
    assert [row.path for row in _children(rows, "")] == ["gov"]
    assert [row.path for row in _children(rows, "gov")] == ["gov.aca"]


def test_a_bracket_keeps_its_bracket_label_over_a_stored_one() -> None:
    schedule = f"{UK_RATES}.uk"
    rows = build_parameter_tree(
        nodes=[TreeNodeSource(name=f"{schedule}[0]", label="First band")],
        parameters=[_parameter(f"{schedule}[0].rate")],
    )

    assert _rows_by_path(rows)[f"{schedule}[0]"].label == "Bracket 1"


def test_parameters_carry_their_ids_and_flags_and_nodes_their_counts() -> None:
    rate = _parameter("gov.example.rate", label="Example rate", household=False)
    rows = build_parameter_tree(
        nodes=[TreeNodeSource(name="gov.example", label="Example policy")],
        parameters=[rate],
    )
    by_path = _rows_by_path(rows)

    leaf = by_path["gov.example.rate"]
    assert leaf.child_type == "parameter"
    assert leaf.parameter_id == rate.id
    assert (leaf.economy, leaf.household) == (True, False)
    assert leaf.child_count is None
    assert leaf.reform_child_count is None
    node = by_path["gov.example"]
    assert node.parameter_id is None
    assert (node.economy, node.household) == (None, None)
    assert (node.child_count, node.reform_child_count) == (1, 1)


def test_a_stored_node_without_children_is_an_empty_node() -> None:
    rows = build_parameter_tree(
        nodes=[TreeNodeSource(name="gov.empty", label="Nothing here")],
        parameters=[_parameter("gov.example.rate")],
    )
    empty = _rows_by_path(rows)["gov.empty"]

    assert empty.child_type == "node"
    assert empty.child_count == 0
    assert empty.reform_child_count == 0
    assert empty.reform_changeable is False
    assert empty.reform_position is None


def test_the_reform_view_keeps_only_what_a_reform_can_change() -> None:
    parameters = [
        _parameter("gov.tax.rate", label="Tax rate", economy=True, household=False),
        _parameter("gov.tax.credit", label="Credit", economy=False, household=True),
        _parameter("gov.tax.hidden", label="Hidden", economy=False, household=False),
        _parameter("gov.unchangeable.only", economy=False, household=False),
        _parameter("gov.abolitions.income_tax", label="Abolish income tax"),
        _parameter("gov.contrib.taxsim.rate", label="TAXSIM rate"),
        _parameter("calibration.gov.target", label="Calibration target"),
    ]
    rows = build_parameter_tree(nodes=[], parameters=parameters)
    by_path = _rows_by_path(rows)

    assert [row.path for row in _reform_children(rows, "")] == ["gov"]
    assert [row.path for row in _reform_children(rows, "gov")] == ["gov.tax"]
    assert [row.path for row in _reform_children(rows, "gov.tax")] == [
        "gov.tax.credit",
        "gov.tax.rate",
    ]
    assert by_path["gov.tax"].child_count == 3
    assert by_path["gov.tax"].reform_child_count == 2
    assert by_path["gov"].child_count == 4
    assert by_path["gov"].reform_child_count == 1
    for path in (
        "gov.tax.hidden",
        "gov.unchangeable",
        "gov.abolitions",
        "gov.contrib",
        "calibration",
    ):
        assert by_path[path].reform_changeable is False
        assert by_path[path].reform_position is None


def test_the_reform_view_is_sorted_by_label_as_v3_shows_it() -> None:
    parameters = [
        _parameter("gov.b_first", label="zebra crossing"),
        _parameter("gov.a_second", label="Apple orchard"),
        _parameter("gov.c_third"),
        _parameter("gov.d_fourth", label="banana_split"),
    ]
    rows = build_parameter_tree(nodes=[], parameters=parameters)

    assert [row.path for row in _children(rows, "gov")] == [
        "gov.a_second",
        "gov.b_first",
        "gov.c_third",
        "gov.d_fourth",
    ]
    assert [row.label for row in _reform_children(rows, "gov")] == [
        "Apple orchard",
        "Banana split",
        "C third",
        "Zebra crossing",
    ]


def test_every_row_has_its_parent_and_counts_match_the_rows() -> None:
    rows = _uk_income_tax_tree()
    by_path = _rows_by_path(rows)

    for row in rows:
        if row.parent_path:
            assert row.parent_path in by_path
        children = [child for child in rows if child.parent_path == row.path]
        if row.child_type == "node":
            assert row.child_count == len(children)
            assert row.reform_child_count == sum(
                child.reform_changeable for child in children
            )
        else:
            assert children == []
    for parent in {row.parent_path for row in rows}:
        positions = [row.position for row in rows if row.parent_path == parent]
        assert sorted(positions) == list(range(len(positions)))


def test_stored_labels_take_the_form_v3_shows_in_both_views() -> None:
    rows = build_parameter_tree(
        nodes=[
            TreeNodeSource(
                name="gov.transport", label="assumed uncapped single bus fare"
            )
        ],
        parameters=[
            _parameter("gov.transport.fare", label="ACA rating area NY (Child_only)"),
        ],
    )
    by_path = _rows_by_path(rows)

    assert by_path["gov.transport"].label == "Assumed uncapped single bus fare"
    assert by_path["gov.transport.fare"].label == "ACA rating area NY (Child only)"
    assert by_path["gov.transport"].reform_changeable is True


def test_schedules_without_a_stored_label_get_one_from_their_name() -> None:
    rows = build_parameter_tree(
        nodes=[],
        parameters=[
            _parameter(f"{UK_RATES}.uk[0].rate"),
            _parameter("gov.aca.age_curves.al[0].amount"),
        ],
    )
    by_path = _rows_by_path(rows)

    assert by_path[f"{UK_RATES}.uk"].label == "Uk"
    assert by_path["gov.aca.age_curves.al"].label == "Al"
    assert by_path[f"{UK_RATES}.uk[0]"].label == "Bracket 1"


AGE_CURVE = "gov.aca.age_curves.al"
STANDARD_DEDUCTION = "gov.irs.deductions.standard.amount"
PY_SHAPED_PARAMETERS = (
    # Bracket parameters labelled as PolicyEngine.py generates them.
    (f"{AGE_CURVE}[0].amount", "ACA premium age curve factors - AL (tier 1 amount)"),
    (
        f"{AGE_CURVE}[0].threshold",
        "ACA premium age curve factors - AL (tier 1 threshold)",
    ),
    (f"{AGE_CURVE}[1].amount", "ACA premium age curve factors - AL (tier 2 amount)"),
    # Breakdown parameters labelled from their parent node's label.
    (f"{STANDARD_DEDUCTION}.SINGLE", "Standard deduction (Single)"),
    (f"{STANDARD_DEDUCTION}.JOINT", "Standard deduction (Joint)"),
)


# The labels the catalog's enum variables give their values.
FILING_STATUS_LABELS = {"SINGLE": frozenset({"Single"}), "JOINT": frozenset({"Joint"})}


def _py_shaped_tree(*, schedule_has_node_row: bool):
    nodes = [TreeNodeSource(name=STANDARD_DEDUCTION, label="Standard deduction")]
    if schedule_has_node_row:
        nodes.append(
            TreeNodeSource(name=AGE_CURVE, label="ACA premium age curve factors - AL")
        )
    return build_parameter_tree(
        nodes=nodes,
        parameters=[
            _parameter(name, label=label) for name, label in PY_SHAPED_PARAMETERS
        ],
        enum_labels=FILING_STATUS_LABELS,
    )


def test_a_tree_from_the_locked_policyengine_py_labels_its_schedule_by_name() -> None:
    """The locked PolicyEngine.py stores no node row for a bracket schedule.

    Without the schedule's stored label, a bracket field's label cannot be told
    from one PolicyEngine.py made, so it is kept. A breakdown parameter's label
    made from its parent node's stored label takes v3's form: its key.
    """
    rows = _py_shaped_tree(schedule_has_node_row=False)
    by_path = _rows_by_path(rows)

    assert by_path[AGE_CURVE].label == "Al"
    assert [(row.label, row.child_count) for row in _children(rows, AGE_CURVE)] == [
        ("Bracket 1", 2),
        ("Bracket 2", 1),
    ]
    assert [row.label for row in _children(rows, f"{AGE_CURVE}[0]")] == [
        "ACA premium age curve factors - AL (tier 1 amount)",
        "ACA premium age curve factors - AL (tier 1 threshold)",
    ]
    assert by_path[STANDARD_DEDUCTION].label == "Standard deduction"
    assert [row.label for row in _children(rows, STANDARD_DEDUCTION)] == [
        "JOINT",
        "SINGLE",
    ]


def test_a_tree_from_a_release_with_schedule_nodes_uses_the_schedule_label() -> None:
    """A PolicyEngine.py release that publishes schedules stores their label."""
    rows = _py_shaped_tree(schedule_has_node_row=True)

    assert _rows_by_path(rows)[AGE_CURVE].label == (
        "ACA premium age curve factors - AL"
    )
    assert [row.label for row in _children(rows, AGE_CURVE)] == [
        "Bracket 1",
        "Bracket 2",
    ]
    # PolicyEngine.py labels each bracket field from the schedule's label;
    # the tree shows the field, as v3 does.
    assert [row.label for row in _children(rows, f"{AGE_CURVE}[0]")] == [
        "Amount",
        "Threshold",
    ]
    assert [row.label for row in _children(rows, f"{AGE_CURVE}[1]")] == ["Amount"]


def test_marginal_bracket_and_nested_breakdown_labels_are_shortened() -> None:
    """A "bracket N" field and a breakdown two levels down take v3's form too."""
    rows = build_parameter_tree(
        nodes=[
            TreeNodeSource(name=f"{UK_RATES}.uk", label="Income Tax main rates"),
            TreeNodeSource(
                name="gov.usda.snap.max_allotment.main",
                label="SNAP maximum allotment",
            ),
        ],
        parameters=[
            _parameter(
                f"{UK_RATES}.uk[1].rate",
                label="Income Tax main rates (bracket 2 rate)",
            ),
            _parameter(
                "gov.usda.snap.max_allotment.main.CONTIGUOUS_US.1",
                label="SNAP maximum allotment (Contiguous US, Household size 1)",
            ),
            _parameter(
                "gov.irs.deductions.standard.amount.HEAD_OF_HOUSEHOLD",
                label="Standard deduction (Head of household)",
            ),
        ],
        enum_labels={"CONTIGUOUS_US": frozenset({"Contiguous US"})},
    )
    by_path = _rows_by_path(rows)

    assert by_path[f"{UK_RATES}.uk[1].rate"].label == "Rate"
    assert by_path["gov.usda.snap.max_allotment.main.CONTIGUOUS_US.1"].label == "1"
    # The parent has no stored label here, so the label is the package's own.
    assert by_path["gov.irs.deductions.standard.amount.HEAD_OF_HOUSEHOLD"].label == (
        "Standard deduction (Head of household)"
    )


def test_stored_labels_that_only_look_generated_are_kept() -> None:
    """A label is shortened only when it is exactly what PolicyEngine.py makes."""
    rows = build_parameter_tree(
        nodes=[
            TreeNodeSource(name=f"{UK_RATES}.uk", label="Income Tax main rates"),
            TreeNodeSource(name=STANDARD_DEDUCTION, label="Standard deduction"),
            TreeNodeSource(name="gov.hmrc", label="HMRC"),
            TreeNodeSource(
                name="gov.dwp.attendance_allowance", label="Attendance Allowance"
            ),
        ],
        parameters=[
            # The bracket number or the field differs from the path's.
            _parameter(
                f"{UK_RATES}.uk[0].rate", label="Income Tax main rates (bracket 2 rate)"
            ),
            _parameter(
                f"{UK_RATES}.uk[0].threshold",
                label="Income Tax main rates (bracket 1 rate)",
            ),
            # Another schedule's label.
            _parameter(f"{UK_RATES}.uk[1].rate", label="Other rates (bracket 2 rate)"),
            # More parts than levels below the labelled ancestor.
            _parameter(
                f"{STANDARD_DEDUCTION}.SINGLE", label="Standard deduction (Single, CA)"
            ),
            # A label of a node that is not an ancestor.
            _parameter(f"{STANDARD_DEDUCTION}.JOINT", label="HMRC (Joint)"),
            # A label the package writes, whose qualifier is not the key's value.
            _parameter(
                "gov.dwp.attendance_allowance.higher",
                label="Attendance Allowance (higher rate)",
            ),
        ],
        enum_labels=FILING_STATUS_LABELS,
    )
    by_path = _rows_by_path(rows)

    assert by_path[f"{UK_RATES}.uk[0].rate"].label == (
        "Income Tax main rates (bracket 2 rate)"
    )
    assert by_path[f"{UK_RATES}.uk[0].threshold"].label == (
        "Income Tax main rates (bracket 1 rate)"
    )
    assert by_path[f"{UK_RATES}.uk[1].rate"].label == "Other rates (bracket 2 rate)"
    assert by_path[f"{STANDARD_DEDUCTION}.SINGLE"].label == (
        "Standard deduction (Single, CA)"
    )
    assert by_path[f"{STANDARD_DEDUCTION}.JOINT"].label == "HMRC (Joint)"
    assert by_path["gov.dwp.attendance_allowance.higher"].label == (
        "Attendance Allowance (higher rate)"
    )


def test_breakdown_labels_whose_enum_labels_contain_commas_are_shortened() -> None:
    """Each level's value is matched whole, so a label with ", " is still one value."""
    schedule = "gov.states.ak.dpa.ssp.payment_standard"
    rows = build_parameter_tree(
        nodes=[TreeNodeSource(name=schedule, label="Alaska SSP payment standard")],
        parameters=[
            _parameter(
                f"{schedule}.INDEPENDENT.COUPLE_BOTH_ELIGIBLE",
                label=(
                    "Alaska SSP payment standard "
                    "(Living independently, Couple, both eligible)"
                ),
            ),
            _parameter(
                f"{schedule}.INDEPENDENT.INDIVIDUAL",
                label="Alaska SSP payment standard (Living independently, Individual)",
            ),
        ],
        enum_labels={
            "INDEPENDENT": frozenset({"Living independently"}),
            "COUPLE_BOTH_ELIGIBLE": frozenset({"Couple, both eligible"}),
            "INDIVIDUAL": frozenset({"Individual"}),
        },
    )
    by_path = _rows_by_path(rows)

    assert by_path[f"{schedule}.INDEPENDENT.COUPLE_BOTH_ELIGIBLE"].label == (
        "COUPLE BOTH ELIGIBLE"
    )
    assert by_path[f"{schedule}.INDEPENDENT.INDIVIDUAL"].label == "INDIVIDUAL"


def test_a_dynamic_may_set_a_parameter_whose_economy_or_household_flag_is_set() -> None:
    assert is_dynamic_settable(economy=True, household=True)
    assert is_dynamic_settable(economy=True, household=False)
    assert is_dynamic_settable(economy=False, household=True)
    assert not is_dynamic_settable(economy=False, household=False)
    # Versions stored before catalog format 2 have no flags, so none is settable.
    assert not is_dynamic_settable(economy=None, household=None)
    assert is_dynamic_settable(economy=None, household=True)


def test_the_dynamic_rule_has_no_path_requirement_unlike_the_reform_rule() -> None:
    top_level = _parameter("simulation.marginal_tax_rate_delta")
    under_gov = _parameter("gov.simulation.labor_supply_responses.elasticities.income")

    assert is_dynamic_settable_parameter(top_level)
    assert not is_reform_changeable_parameter(top_level)
    assert is_dynamic_settable_parameter(under_gov)


def _us_dynamic_tree_sources() -> tuple[list, list]:
    nodes = [
        TreeNodeSource(name="gov", label="Government"),
        TreeNodeSource(name="gov.simulation", label="Simulation"),
        TreeNodeSource(name="simulation", label="Simulation"),
    ]
    parameters = [
        _parameter(
            "gov.simulation.capital_gains_responses.elasticity",
            label="capital gains elasticity",
        ),
        _parameter("simulation.marginal_tax_rate_delta"),
        _parameter(
            "simulation.marginal_tax_rate_adults",
            label="Number of adults to simulate a marginal tax rate for",
            economy=True,
            household=False,
        ),
        _parameter("simulation.hidden", economy=False, household=False),
    ]
    return nodes, parameters


def test_a_tree_built_with_the_dynamic_rule_lists_what_a_dynamic_may_set() -> None:
    nodes, parameters = _us_dynamic_tree_sources()

    rows = build_parameter_tree(
        nodes=nodes, parameters=parameters, is_changeable=is_dynamic_settable_parameter
    )
    by_path = _rows_by_path(rows)

    assert [row.path for row in _children(rows, "")] == ["gov", "simulation"]
    assert [row.path for row in _reform_children(rows, "")] == ["gov", "simulation"]
    assert [row.path for row in _reform_children(rows, "simulation")] == [
        "simulation.marginal_tax_rate_delta",
        "simulation.marginal_tax_rate_adults",
    ]
    assert by_path["simulation"].child_count == 3
    assert by_path["simulation"].reform_child_count == 2
    assert by_path["simulation.hidden"].reform_changeable is False
    assert by_path["simulation.hidden"].reform_position is None
    assert by_path["simulation.marginal_tax_rate_delta"].label == (
        "Marginal tax rate delta"
    )
    assert by_path["gov.simulation.capital_gains_responses.elasticity"].label == (
        "Capital gains elasticity"
    )


def test_the_tree_keeps_the_reform_rule_unless_another_is_given() -> None:
    nodes, parameters = _us_dynamic_tree_sources()

    rows = build_parameter_tree(nodes=nodes, parameters=parameters)

    assert [row.path for row in _reform_children(rows, "")] == ["gov"]
    assert _rows_by_path(rows)["simulation"].reform_changeable is False


def test_enum_labels_map_each_value_name_to_every_label_given_it() -> None:
    labels = enum_labels_by_value(
        [
            ("SINGLE", "Single"),
            ("JOINT", "Joint"),
            ("SINGLE", "Single person"),
            ("NONE", None),
            ("ONE", 1),
        ]
    )

    assert labels == {
        "SINGLE": frozenset({"Single", "Single person"}),
        "JOINT": frozenset({"Joint"}),
        "ONE": frozenset({"1"}),
    }


SNAP_ALLOTMENT = "gov.usda.snap.max_allotment"
SC_CENTER_RATES = "gov.states.sc.dss.ccap.rates.center"
UK_INCOME_TAX_RATES = "gov.hmrc.income_tax.rates.uk"


def test_a_logical_parameter_key_follows_the_model_explorers_rule() -> None:
    """The key is the model explorer's ``getParameterGroup`` (``policyengine-model``).

    It drops the first ``[n]`` and everything after it, then trailing parts
    that are all capitals (two characters or more) or all digits, keeping at
    least one part.
    """
    logical_parameter_key = parameter_tree.logical_parameter_key
    breakdown = f"{SNAP_ALLOTMENT}.main.CONTIGUOUS_US.1"
    assert logical_parameter_key(breakdown) == f"{SNAP_ALLOTMENT}.main"
    assert logical_parameter_key(f"{UK_INCOME_TAX_RATES}[1].threshold") == (
        UK_INCOME_TAX_RATES
    )
    assert logical_parameter_key("gov.example.rates[0].amount.SINGLE") == (
        "gov.example.rates"
    )
    assert logical_parameter_key("gov.example.rates[0]") == "gov.example.rates"
    # A single capital is a name of its own, as is a part with a lower-case letter.
    assert logical_parameter_key(f"{SC_CENTER_RATES}.FULL_TIME.A.UNDER_1.URBAN") == (
        f"{SC_CENTER_RATES}.FULL_TIME.A"
    )
    assert logical_parameter_key(f"{SC_CENTER_RATES}.FULL_TIME.A_PLUS.AGE_1.RURAL") == (
        SC_CENTER_RATES
    )
    assert logical_parameter_key("gov.example.amount.Single") == (
        "gov.example.amount.Single"
    )
    assert logical_parameter_key("gov.example.amount.2A") == "gov.example.amount.2A"
    # Only trailing parts go: capitals inside the name stay.
    assert logical_parameter_key("gov.irs.SALT.cap") == "gov.irs.SALT.cap"
    assert logical_parameter_key("gov.example.UK_2") == "gov.example"
    # At least one part stays.
    assert logical_parameter_key("gov.1") == "gov"
    assert logical_parameter_key("ABC.DEF") == "ABC"
    assert logical_parameter_key("gov.example.rate") == "gov.example.rate"


def _counting_tree() -> tuple[ParameterTreeChildRow, ...]:
    """Build a tree with a bracket schedule, breakdowns and ``.abolition`` paths.

    South Carolina's child care rates are a breakdown whose ``FULL_TIME``
    folder holds three logical parameters of its own (``FULL_TIME.A``, ``.B``
    and ``.C``) and cases of ``center`` itself (``FULL_TIME.A_PLUS``).
    """
    names = [
        f"{SC_CENTER_RATES}.FULL_TIME.A_PLUS.UNDER_1.URBAN",
        f"{SC_CENTER_RATES}.FULL_TIME.A_PLUS.UNDER_1.RURAL",
        f"{SC_CENTER_RATES}.FULL_TIME.A.UNDER_1.URBAN",
        f"{SC_CENTER_RATES}.FULL_TIME.A.AGE_1.RURAL",
        f"{SC_CENTER_RATES}.FULL_TIME.B.UNDER_1.URBAN",
        f"{SC_CENTER_RATES}.FULL_TIME.C.UNDER_1.URBAN",
        f"{SC_CENTER_RATES}.HALF_TIME.A_PLUS.UNDER_1.URBAN",
        f"{SC_CENTER_RATES}.HALF_TIME.A.UNDER_1.URBAN",
        f"{SNAP_ALLOTMENT}.main.CONTIGUOUS_US.1",
        f"{SNAP_ALLOTMENT}.main.CONTIGUOUS_US.2",
        f"{SNAP_ALLOTMENT}.main.AK_URBAN.1",
        f"{SNAP_ALLOTMENT}.additional.CONTIGUOUS_US",
        "gov.irs.income.bracket.rates[0].rate",
        "gov.irs.income.bracket.rates[0].threshold",
        "gov.irs.income.bracket.rates[1].rate",
        "gov.irs.income.bracket.cap",
        "gov.irs.credits.education.american_opportunity_credit.abolition",
        "gov.irs.credits.education.american_opportunity_credit.amount",
        "gov.irs.credits.education.rate_abolition",
        "gov.abolitions.snap",
        "gov.abolitions.ssi",
    ]
    return build_parameter_tree(
        nodes=[
            TreeNodeSource(name="gov", label=None),
            TreeNodeSource(name="gov.empty", label="Nothing here"),
        ],
        parameters=[_parameter(name) for name in names],
    )


def test_folders_count_the_logical_parameters_at_or_below_them() -> None:
    by_path = _rows_by_path(_counting_tree())

    def count(path: str) -> int | None:
        return by_path[path].logical_parameter_count

    # center itself, FULL_TIME.A, .B, .C and HALF_TIME.A.
    assert count(SC_CENTER_RATES) == 5
    # As on the live page: FULL_TIME's own three, not center's cases in it.
    assert count(f"{SC_CENTER_RATES}.FULL_TIME") == 3
    assert count(f"{SC_CENTER_RATES}.HALF_TIME") == 1
    assert count(f"{SC_CENTER_RATES}.FULL_TIME.A") == 1
    assert count(f"{SNAP_ALLOTMENT}") == 2
    assert count(f"{SNAP_ALLOTMENT}.main") == 1
    assert count(f"{SNAP_ALLOTMENT}.additional") == 1
    # The schedule is one logical parameter; cap is another.
    assert count("gov.irs.income.bracket") == 2
    assert count("gov.irs.income.bracket.rates") == 1
    # A path containing ".abolition" isn't counted, as on the live page.
    assert count("gov.irs.credits.education.american_opportunity_credit") == 1
    assert count("gov.irs.credits.education") == 2
    assert count("gov.abolitions") == 0
    # The schedule, cap, the credit's amount and rate_abolition.
    assert count("gov.irs") == 4
    assert count("gov") == 11
    assert count("gov.empty") == 0


def test_a_folder_holding_only_parts_of_a_logical_parameter_above_it_counts_1() -> None:
    by_path = _rows_by_path(_counting_tree())

    for path in (
        "gov.irs.income.bracket.rates[0]",
        "gov.irs.income.bracket.rates[1]",
        f"{SNAP_ALLOTMENT}.main.CONTIGUOUS_US",
        f"{SNAP_ALLOTMENT}.main.AK_URBAN",
        f"{SC_CENTER_RATES}.FULL_TIME.A_PLUS",
        f"{SC_CENTER_RATES}.FULL_TIME.A_PLUS.UNDER_1",
        f"{SC_CENTER_RATES}.FULL_TIME.A.UNDER_1",
    ):
        assert by_path[path].child_type == "node"
        assert by_path[path].logical_parameter_count == 1, path


def test_parameter_rows_have_no_logical_parameter_count() -> None:
    rows = _counting_tree()

    for row in rows:
        if row.child_type == "parameter":
            assert row.logical_parameter_count is None, row.path
        else:
            assert row.logical_parameter_count is not None, row.path


def test_the_logical_count_counts_every_parameter_in_both_views() -> None:
    """A parameter a reform can't change still counts: there is one count."""
    rows = build_parameter_tree(
        nodes=[],
        parameters=[
            _parameter("gov.tax.rate", economy=True, household=False),
            _parameter("gov.tax.hidden", economy=False, household=False),
            _parameter("gov.tax.amount.SINGLE", economy=False, household=False),
            _parameter("gov.tax.amount.JOINT", economy=False, household=False),
        ],
    )
    tax = _rows_by_path(rows)["gov.tax"]

    assert tax.reform_child_count == 1
    assert tax.logical_parameter_count == 3


def test_a_dynamic_tree_counts_its_folders_logical_parameters() -> None:
    nodes, parameters = _us_dynamic_tree_sources()

    rows = build_parameter_tree(
        nodes=nodes, parameters=parameters, is_changeable=is_dynamic_settable_parameter
    )
    by_path = _rows_by_path(rows)

    assert by_path["simulation"].logical_parameter_count == 3
    assert by_path["gov"].logical_parameter_count == 1
    assert by_path["gov.simulation"].logical_parameter_count == 1
    assert by_path["simulation.hidden"].logical_parameter_count is None
