"""Each catalog version's parameter tree, as rows of direct children.

The tree is built from a catalog version's parameter and node records: catalog
publication builds it from the installed packages' catalog, for the versions it
publishes and for the installed version when it is stored with catalog format 2
but without a tree. Every node and parameter of the version is one row, under
the path of its parent (the empty string for top-level paths).

A ``[`` starts a child as a ``.`` does: a bracket schedule such as
``gov.hmrc.income_tax.rates.uk`` is one node whose children are its brackets
``uk[0]``, ``uk[1]`` and so on, labelled "Bracket 1", "Bracket 2"; a bracket's
own children (``rate``, ``threshold``) are unchanged. Labels take the form
the app's newer interface (v3) shows, in every view: a stored label with its
underscores as spaces and its first letter upper-cased, or, for a path with no
stored label, the last part of its name in the same form.

PolicyEngine.py stores a label it makes itself for a parameter that has none:
a bracket field gets its schedule's label and the bracket (``"Income Tax main
rates (bracket 1 rate)"``), and a breakdown parameter its breakdown parent's
label and its keys (``"Standard deduction (Single)"``). The tree shows such a
label as v3 shows the parameter today, by the last part of its name, when it is
what PolicyEngine.py makes from the stored labels above it: for a breakdown,
one value per level below the labelled ancestor, each the key itself, the label
an enum variable gives the key, or a dimension label followed by the key. A
label the package writes in exactly one of those forms cannot be told apart and
is shortened too: UK "Maximum LHA (category A)" shows as "A". Other catalog
reads keep PolicyEngine.py's label.

Each row also records whether a reform can change it, which mirrors the tree
the app's newer interface builds from v1 metadata
(``app/src/libs/buildParameterTree.ts``): a parameter under ``gov`` whose
economy or household flag is set and whose path names neither ``taxsim``,
``gov.abolitions`` nor ``pycache``, and every node with such a parameter
below it. Trees are written only for versions with catalog format 2, so every
parameter has both flags.

The dynamic parameter tree (``/v2/dynamic-parameters/children``) is built
with the same function on each request, from a version's dynamic parameters
and the stored labels of their ancestor nodes, with
``is_dynamic_settable_parameter`` in place of the reform rule: a dynamic
parameter whose economy or household flag is set, with no path requirement
(C1 · 46, Q5). Its rows' ``reform_*`` fields then describe the parameters a
dynamic may set.

Each node row also counts the logical parameters at or below it, as the
model explorer (``policyengine-model``) counts them on a folder's card:
``logical_parameter_key`` gives each parameter its logical parameter, which
holds every bracket of a schedule and every case of a breakdown (a name part
in capitals, such as ``CONTIGUOUS_US``, or in digits). A node counts the
logical parameters that it is or that are below it; one that holds only parts
of a logical parameter above it, such as a bracket, counts 1. A parameter
whose path contains ``.abolition`` isn't counted, as the explorer hides it.
The count covers every parameter of the tree, in both views, and only those:
the policy tree leaves out model assumptions and the dynamic tree holds only
them, so ``gov``, which both trees have, counts fewer than the explorer's
``gov``, which holds every parameter. A folder counts every logical
parameter of its subtree, whatever group the explorer shows it in: the
explorer's UK view shows Scotland's income tax rates
(``gov.hmrc.income_tax.rates.scotland``) with the devolved governments and
leaves them out of the HMRC folders above them, which count them here.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from uuid import UUID

REFORM_TREE_PREFIX = "gov."
REFORM_EXCLUDED_PATH_PARTS = ("taxsim", "gov.abolitions", "pycache")

_BRACKET_INDEX = re.compile(r"\[(\d+)\]$")
_NAME_PARTS = re.compile(r"[.\[]")
_BRACKET_FIELD = re.compile(r"^(?P<schedule>.+)\[(?P<index>\d+)\]\.(?P<field>\w+)$")
# The model explorer's getParameterGroup, in JavaScript's ASCII classes: the
# first bracket and everything after it, then a trailing case of a breakdown.
_FROM_FIRST_BRACKET = re.compile(r"\[[0-9]+\].*")
_BREAKDOWN_CASE = re.compile(r"[A-Z][A-Z_0-9]+|[0-9]+")
LOGICAL_COUNT_EXCLUDED_PATH_PART = ".abolition"

ChildType = Literal["node", "parameter"]


@dataclass(frozen=True, slots=True)
class TreeNodeSource:
    """A parameter node of a catalog version: its name and stored label."""

    name: str
    label: str | None


@dataclass(frozen=True, slots=True)
class TreeParameterSource:
    """A parameter of a catalog version: its stored ID, name, label and flags."""

    id: UUID
    name: str
    label: str | None
    economy: bool | None
    household: bool | None


@dataclass(frozen=True, slots=True)
class ParameterTreeChildRow:
    """One direct child in a version's parameter tree.

    ``position`` orders the children of one parent; ``reform_position`` orders
    only those a reform can change and is None for the others. Node rows carry
    their direct child counts (all children, and those a reform can change)
    and their count of logical parameters; parameter rows carry the
    parameter's ID and flags instead.
    """

    parent_path: str
    path: str
    position: int
    label: str
    child_type: ChildType
    child_count: int | None
    reform_changeable: bool
    reform_position: int | None
    reform_child_count: int | None
    logical_parameter_count: int | None
    parameter_id: UUID | None
    economy: bool | None
    household: bool | None


def parent_path(path: str) -> str:
    """Return the path of a node's or parameter's parent, or "" at the top."""
    delimiter_index = max(path.rfind("."), path.rfind("["))
    return path[:delimiter_index] if delimiter_index > 0 else ""


def logical_parameter_key(name: str) -> str:
    """Return the logical parameter a parameter belongs to, as the explorer names it.

    It is ``getParameterGroup`` of ``policyengine-model``'s model explorer:
    the name without its first ``[n]`` and everything after it, then without
    trailing parts that are all capitals (two or more characters, such as
    ``CONTIGUOUS_US``) or all digits, keeping at least one part.
    ``gov.usda.snap.max_allotment.main.CONTIGUOUS_US.1`` belongs to
    ``gov.usda.snap.max_allotment.main``, and a bracket's ``rate`` to its
    schedule.
    """
    parts = _FROM_FIRST_BRACKET.sub("", name, count=1).split(".")
    while len(parts) > 1 and _BREAKDOWN_CASE.fullmatch(parts[-1]):
        parts.pop()
    return ".".join(parts)


def bracket_index(path: str) -> int | None:
    """Return the index of a bracket path such as ``rates.uk[0]``, else None."""
    match = _BRACKET_INDEX.search(path)
    return int(match.group(1)) if match else None


def display_label(label: str) -> str:
    """Return a label as v3 shows it: underscores as spaces, first letter upper."""
    words = label.replace("_", " ")
    return words[:1].upper() + words[1:]


def generated_label(path: str) -> str:
    """Return a label made from the last part of a name, as v3 makes one."""
    return display_label(_NAME_PARTS.split(path)[-1])


def _is_generated_bracket_label(
    path: str, label: str, stored_labels: dict[str, str | None]
) -> bool:
    """Return whether a bracket field's label is the one PolicyEngine.py makes.

    It names the schedule's stored label, then the bracket number and field.
    """
    match = _BRACKET_FIELD.match(path)
    if match is None:
        return False
    schedule_label = stored_labels.get(match.group("schedule"))
    if not schedule_label:
        return False
    number = int(match.group("index")) + 1
    field = match.group("field")
    return label in {
        f"{schedule_label} ({kind} {number} {field})" for kind in ("bracket", "tier")
    }


def _matches_dimension_values(
    text: str, keys: Sequence[str], enum_labels: Mapping[str, frozenset[str]]
) -> bool:
    """Return whether text is one value per key, joined by ", ", as .py writes them.

    A value is the key itself, a label an enum variable gives the key, or a
    dimension label followed by the key ("Household size 1"). Each value is
    matched whole, so a label that contains ", " is still one value.
    """
    if not keys:
        return not text
    key, rest = keys[0], keys[1:]
    separator = ", " if rest else ""
    for value in (key, *sorted(enum_labels.get(key, ()))):
        head = value + separator
        if rest and text.startswith(head):
            if _matches_dimension_values(text[len(head) :], rest, enum_labels):
                return True
        elif not rest and text == value:
            return True
    marker = f" {key}{separator}"
    position = text.find(marker, 1)
    while position != -1:
        remainder = text[position + len(marker) :]
        if (
            ", " not in text[:position]
            and (rest or not remainder)
            and _matches_dimension_values(remainder, rest, enum_labels)
        ):
            return True
        position = text.find(marker, position + 1)
    return False


def _is_generated_breakdown_label(
    path: str,
    label: str,
    stored_labels: dict[str, str | None],
    enum_labels: Mapping[str, frozenset[str]],
) -> bool:
    """Return whether a breakdown parameter's label is the one PolicyEngine.py makes.

    It names an ancestor's stored label, then one value per level below it.
    """
    for ancestor in _ancestors(path):
        ancestor_label = stored_labels.get(ancestor)
        if not ancestor_label:
            continue
        prefix = f"{ancestor_label} ("
        if not (label.startswith(prefix) and label.endswith(")")):
            continue
        below = path[len(ancestor) + 1 :]
        if "[" in below:
            continue
        if _matches_dimension_values(
            label[len(prefix) : -1], below.split("."), enum_labels
        ):
            return True
    return False


def _child_label(
    path: str,
    stored_label: str | None,
    stored_labels: dict[str, str | None],
    enum_labels: Mapping[str, frozenset[str]],
) -> str:
    index = bracket_index(path)
    if index is not None:
        return f"Bracket {index + 1}"
    if not (stored_label and stored_label.strip()):
        return generated_label(path)
    if _is_generated_bracket_label(
        path, stored_label, stored_labels
    ) or _is_generated_breakdown_label(path, stored_label, stored_labels, enum_labels):
        return generated_label(path)
    return display_label(stored_label)


def is_reform_changeable(
    name: str, *, economy: bool | None, household: bool | None
) -> bool:
    """Return whether a reform can change the named parameter, as v3 decides.

    The parameter is under ``gov``, its path names neither ``taxsim``,
    ``gov.abolitions`` nor ``pycache``, and its economy or household flag is
    set; a parameter without flags is not changeable.
    """
    if not name.startswith(REFORM_TREE_PREFIX):
        return False
    if any(part in name for part in REFORM_EXCLUDED_PATH_PARTS):
        return False
    return bool(economy) or bool(household)


def is_reform_changeable_parameter(parameter: TreeParameterSource) -> bool:
    """Return whether a reform can change this parameter, as v3's tree decides."""
    return is_reform_changeable(
        parameter.name, economy=parameter.economy, household=parameter.household
    )


def is_dynamic_settable(*, economy: bool | None, household: bool | None) -> bool:
    """Return whether a dynamic may set a dynamic parameter with these flags.

    Its economy or household flag is set (C1 · 46, Q5). Unlike
    ``is_reform_changeable``, the rule names no path, so the US top-level
    ``simulation.*`` parameters qualify. A parameter without flags, stored
    before catalog format 2, is not settable. ``POST /v2/dynamics`` doesn't
    apply the rule: it accepts any dynamic parameter of the version.
    """
    return bool(economy) or bool(household)


def is_dynamic_settable_parameter(parameter: TreeParameterSource) -> bool:
    """Return whether a dynamic may set this dynamic parameter."""
    return is_dynamic_settable(economy=parameter.economy, household=parameter.household)


def enum_labels_by_value(
    enum_values: Iterable[tuple[str, object]],
) -> dict[str, frozenset[str]]:
    """Return the labels a version's enum variables give each value's name.

    ``enum_values`` holds each enum value's name and label, from every enum
    variable of the version; a value without a label adds none. Labels are
    compared as text, as ``build_parameter_tree`` reads them.
    """
    labels: dict[str, set[str]] = defaultdict(set)
    for value, label in enum_values:
        if label is not None:
            labels[value].add(str(label))
    return {value: frozenset(names) for value, names in labels.items()}


def _ancestors(path: str) -> list[str]:
    ancestors = []
    current = parent_path(path)
    while current:
        ancestors.append(current)
        current = parent_path(current)
    return ancestors


def _position_key(path: str) -> tuple[int, int, str]:
    index = bracket_index(path)
    if index is not None:
        return (0, index, "")
    return (1, 0, path)


def _reform_position_key(path: str, label: str) -> tuple[int, int, str, str]:
    index = bracket_index(path)
    if index is not None:
        return (0, index, "", "")
    return (1, 0, label.casefold(), path)


@dataclass(frozen=True, slots=True)
class _TreeIndex:
    """The maps a version's tree rows are built from."""

    children: dict[str, list[str]]
    labels: dict[str, str]
    changeable: frozenset[str]
    parameters_by_path: dict[str, TreeParameterSource]
    logical_parameter_counts: dict[str, int]

    def row(
        self, path: str, *, parent: str, position: int, reform_position: int | None
    ) -> ParameterTreeChildRow:
        direct_children = self.children.get(path, [])
        parameter = self.parameters_by_path.get(path)
        leaf = parameter if parameter is not None and not direct_children else None
        return ParameterTreeChildRow(
            parent_path=parent,
            path=path,
            position=position,
            label=self.labels[path],
            child_type="node" if leaf is None else "parameter",
            child_count=len(direct_children) if leaf is None else None,
            reform_changeable=path in self.changeable,
            reform_position=reform_position,
            reform_child_count=(
                sum(child in self.changeable for child in direct_children)
                if leaf is None
                else None
            ),
            logical_parameter_count=(
                self.logical_parameter_counts.get(path, 0) if leaf is None else None
            ),
            parameter_id=None if leaf is None else leaf.id,
            economy=None if leaf is None else leaf.economy,
            household=None if leaf is None else leaf.household,
        )


def _stored_label(
    path: str,
    stored_labels: dict[str, str | None],
    parameters_by_path: dict[str, TreeParameterSource],
) -> str | None:
    if path in stored_labels:
        return stored_labels[path]
    parameter = parameters_by_path.get(path)
    return None if parameter is None else parameter.label


def _logical_parameter_counts(
    parameters: Iterable[TreeParameterSource],
) -> dict[str, int]:
    """Return each path's count of logical parameters at or below it.

    A parameter adds its logical parameter to the path that names it and to
    every path above that one. A path that holds a counted parameter but
    no logical parameter of its own or below it, such as a bracket, counts 1.
    Paths with no counted parameter are left out.
    """
    keys_by_path: defaultdict[str, set[str]] = defaultdict(set)
    holding: set[str] = set()
    for parameter in parameters:
        if LOGICAL_COUNT_EXCLUDED_PATH_PART in parameter.name:
            continue
        key = logical_parameter_key(parameter.name)
        holding.update(_ancestors(parameter.name))
        for path in (key, *_ancestors(key)):
            keys_by_path[path].add(key)
    counts = {path: len(keys) for path, keys in keys_by_path.items()}
    for path in holding:
        counts.setdefault(path, 1)
    return counts


def build_parameter_tree(
    *,
    nodes: Iterable[TreeNodeSource],
    parameters: Iterable[TreeParameterSource],
    enum_labels: Mapping[str, frozenset[str]] | None = None,
    is_changeable: Callable[
        [TreeParameterSource], bool
    ] = is_reform_changeable_parameter,
) -> tuple[ParameterTreeChildRow, ...]:
    """Return one row per node and parameter of a version, parents first.

    ``enum_labels`` maps each enum value's name to the labels the version's
    enum variables give it, for recognising labels PolicyEngine.py made.
    ``is_changeable`` says which parameters the rows' ``reform_*`` fields
    keep: a reform's (the default), or, for the dynamic parameter tree,
    ``is_dynamic_settable_parameter``.
    """
    parameters_by_path = {parameter.name: parameter for parameter in parameters}
    stored_labels = {node.name: node.label for node in nodes}
    paths = set(stored_labels) | set(parameters_by_path)
    for path in list(paths):
        paths.update(_ancestors(path))
    paths.discard("")

    changeable: set[str] = set()
    for parameter in parameters_by_path.values():
        if is_changeable(parameter):
            changeable.add(parameter.name)
            changeable.update(_ancestors(parameter.name))

    children: defaultdict[str, list[str]] = defaultdict(list)
    for path in paths:
        children[parent_path(path)].append(path)

    index = _TreeIndex(
        children=dict(children),
        labels={
            path: _child_label(
                path,
                _stored_label(path, stored_labels, parameters_by_path),
                stored_labels,
                enum_labels or {},
            )
            for path in paths
        },
        changeable=frozenset(changeable),
        parameters_by_path=parameters_by_path,
        logical_parameter_counts=_logical_parameter_counts(parameters_by_path.values()),
    )
    rows: list[ParameterTreeChildRow] = []
    for parent in sorted(index.children, key=lambda path: (path.count("."), path)):
        siblings = sorted(index.children[parent], key=_position_key)
        reform_siblings = sorted(
            (path for path in siblings if path in index.changeable),
            key=lambda path: _reform_position_key(path, index.labels[path]),
        )
        reform_positions = {path: order for order, path in enumerate(reform_siblings)}
        rows.extend(
            index.row(
                path,
                parent=parent,
                position=position,
                reform_position=reform_positions.get(path),
            )
            for position, path in enumerate(siblings)
        )
    return tuple(rows)
