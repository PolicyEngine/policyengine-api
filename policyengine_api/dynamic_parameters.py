"""Which parameters a dynamic holds, and which current name an old one has.

A dynamic holds the model's assumptions: every parameter under
``gov.simulation.``, in every country, the US's top-level ``simulation.``
tree (C1 · 35, Q1) and the UK's ``gov.dynamic.`` (C1 · 46, Q6). These are
behavioural responses, model settings and data assumptions, which a report
applies alongside a policy. Parameters a country package adds later under
these prefixes belong to dynamics with no code change. From policyengine-uk
2.174.1 to at least 2.179.2, ``gov.dynamic.`` holds one parameter,
``gov.dynamic.obr_labour_supply_assumptions``, a yes/no switch.

The rule is used in these places:

- Catalog publication stores these parameters and their current-law values
  in ``dynamic_parameters`` and ``dynamic_parameter_values`` (C1 · 50), and
  every other parameter in ``parameters``; a dynamic's values are
  ``dynamic_parameter_values`` rows. The policy tree and search file leave
  them out, with the folders that hold only them
  (``is_dynamic_parameter_path``).
- ``POST /v2/policies`` refuses a policy that sets any such parameter, and
  ``POST /v2/dynamics`` refuses a dynamic that sets any other: each finds the
  IDs it lacks in the other table and names them.
- The copy of each v1 policy into v2 splits the v1 policy's values with
  ``split_legacy_policy_json``: these values become a dynamic and the rest
  the policy.
- The one-time migration splits v1 policies with the same functions.

C1 · 50's revision, which moved the rows stored before, keeps its own copy of
the prefixes, and a test keeps the two the same.

The UK renamed two groups of parameters, and a stored policy or dynamic names
each parameter by its current name only:

- ``gov.simulation.labor_supply_responses`` became
  ``gov.simulation.labour_supply_responses`` on 2026-05-01. The UK catalog
  has only the new names. In the US, ``labor_supply_responses`` is the
  parameter's own name and is never rewritten.
- Ten National Insurance rates and thresholds became brackets of the
  ``employee_scale``, ``employer_scale`` and ``contribution_scale`` scales
  (``UK_OLD_NATIONAL_INSURANCE_PATHS``). policyengine-uk keeps each old path
  as another name for its bracket's rate or threshold, so the UK catalog has
  both.

``canonical_parameter_name`` gives a parameter's current name, and
``with_current_parameter_names`` a whole v1 policy's. They are used in these
places:

- ``POST /{country_id}/policy`` stores and hashes a policy under current
  names, and ``POST /v2/policies`` and ``POST /v2/dynamics`` store the
  current parameter's ID for an old one's.
- The copy of each v1 policy into v2 renames before it splits.
- ``scripts/rewrite_stored_policies.py paths`` moves the policies stored
  under old names before the create routes renamed them.

The module imports nothing from the package, so validators, transformations
and command-line code can all import it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Mapping

    from policyengine_api.supported_countries import SupportedCountryId

GOV_SIMULATION_PREFIX: Final = "gov.simulation."
UK_GOV_DYNAMIC_PREFIX: Final = "gov.dynamic."
DYNAMIC_PARAMETER_PREFIXES: Final[Mapping[SupportedCountryId, tuple[str, ...]]] = {
    "uk": (GOV_SIMULATION_PREFIX, UK_GOV_DYNAMIC_PREFIX),
    "us": (GOV_SIMULATION_PREFIX, "simulation."),
}
UK_OLD_LABOUR_SUPPLY_PREFIX: Final = "gov.simulation.labor_supply_responses."
UK_LABOUR_SUPPLY_PREFIX: Final = "gov.simulation.labour_supply_responses."
# policyengine-uk's NI_LEGACY_PATHS (policyengine_uk/utils/ni_parameter_scales.py):
# each old path, and the path of the scale bracket's rate or threshold it names.
UK_OLD_NATIONAL_INSURANCE_PATHS: Final[Mapping[str, str]] = {
    f"gov.hmrc.national_insurance.{old_path}": (
        f"gov.hmrc.national_insurance.{current_path}"
    )
    for old_path, current_path in (
        ("class_1.rates.employee.main", "class_1.employee_scale[1].rate"),
        ("class_1.rates.employee.additional", "class_1.employee_scale[2].rate"),
        (
            "class_1.thresholds.primary_threshold",
            "class_1.employee_scale[1].threshold",
        ),
        (
            "class_1.thresholds.upper_earnings_limit",
            "class_1.employee_scale[2].threshold",
        ),
        ("class_1.rates.employer", "class_1.employer_scale[1].rate"),
        (
            "class_1.thresholds.secondary_threshold",
            "class_1.employer_scale[1].threshold",
        ),
        ("class_4.rates.main", "class_4.contribution_scale[1].rate"),
        ("class_4.rates.additional", "class_4.contribution_scale[2].rate"),
        (
            "class_4.thresholds.lower_profits_limit",
            "class_4.contribution_scale[1].threshold",
        ),
        (
            "class_4.thresholds.upper_profits_limit",
            "class_4.contribution_scale[2].threshold",
        ),
    )
}
_BARE_YEAR = re.compile(r"[0-9]{4}")


class ConflictingParameterSpellingsError(ValueError):
    """A v1 policy sets one parameter under its old and current names, and they differ.

    Both names' values are period objects, merged into one; the policy is
    refused when either is not a period object, or when the two give different
    values to periods that share a date. ``parameter_names`` holds the old
    name, then the current one.
    """

    def __init__(self, old_name: str, current_name: str) -> None:
        """Name the parameter's two names."""
        self.parameter_names = (old_name, current_name)
        super().__init__(old_name, current_name)

    def __str__(self) -> str:
        """Name both paths."""
        old_name, current_name = self.parameter_names
        return (
            f"{old_name!r} is an old name of {current_name!r}, and the policy "
            "sets both, with different values"
        )


@dataclass(frozen=True)
class LegacyPolicySplit:
    """A v1 policy's ``{path: {period: value}}`` object, split in two.

    ``dynamic_values`` holds the parameters a dynamic holds, and
    ``policy_values`` the rest, each keyed by the parameter's current name.
    Either may be empty.
    """

    policy_values: dict[str, object]
    dynamic_values: dict[str, object]


def is_dynamic_parameter(country_id: SupportedCountryId, parameter_name: str) -> bool:
    """Return whether the country's parameter belongs in a dynamic, not a policy."""
    return parameter_name.startswith(DYNAMIC_PARAMETER_PREFIXES[country_id])


def is_dynamic_parameter_path(country_id: SupportedCountryId, path: str) -> bool:
    """Return whether a node or parameter path holds only model assumptions.

    That is a dynamic folder itself (``gov.simulation``, US ``simulation``, UK
    ``gov.dynamic``) or anything below one, a bracket included: the path
    followed by ``.`` starts with one of the country's prefixes. ``gov`` holds
    policy parameters too, so it is not one. For a parameter's name this is
    ``is_dynamic_parameter``. The policy tree and search file leave these
    paths out, and C1 · 50's revision deletes their stored tree rows by the
    same rule.
    """
    return f"{path}.".startswith(DYNAMIC_PARAMETER_PREFIXES[country_id])


def canonical_parameter_name(
    country_id: SupportedCountryId, parameter_name: str
) -> str:
    """Return the parameter's current name: the UK's old names rewritten."""
    if country_id != "uk":
        return parameter_name
    if parameter_name.startswith(UK_OLD_LABOUR_SUPPLY_PREFIX):
        return UK_LABOUR_SUPPLY_PREFIX + parameter_name.removeprefix(
            UK_OLD_LABOUR_SUPPLY_PREFIX
        )
    return UK_OLD_NATIONAL_INSURANCE_PATHS.get(parameter_name, parameter_name)


def _dates_covered(period_key: object) -> tuple[date, date]:
    """Return the first and last dates a stored period key may apply to.

    A ``start.end`` key covers those dates. A lone date or year has no end:
    policyengine-core applies it from its start onward, so it is taken to
    cover every later date. Any other key is taken to cover every date. This
    only says whether two keys may share a date, and is no reader of the
    country packages' period keys.
    """
    if type(period_key) is not str:
        return date.min, date.max
    start_text, _, end_text = period_key.partition(".")
    if _BARE_YEAR.fullmatch(start_text):
        start_text = f"{start_text}-01-01"
    try:
        return (
            date.fromisoformat(start_text),
            date.fromisoformat(end_text) if end_text else date.max,
        )
    except ValueError:
        return date.min, date.max


def _merged_period_values(
    old_name_values: object, current_name_values: object
) -> dict[object, object] | None:
    """Merge the period objects of a parameter's two names.

    Of two periods with one start date, the one that ends later is kept: their
    values are equal, and API v2 holds one value from each start date. Return
    None when the two names disagree.
    """
    if type(old_name_values) is not dict or type(current_name_values) is not dict:
        return None
    replaced_old_keys, replaced_current_keys = set(), set()
    for old_key, old_value in old_name_values.items():
        old_start, old_end = _dates_covered(old_key)
        for current_key, current_value in current_name_values.items():
            current_start, current_end = _dates_covered(current_key)
            if old_start > current_end or current_start > old_end:
                continue
            if old_value != current_value:
                return None
            # A key whose dates can't be read starts at date.min.
            if old_start != current_start or old_start == date.min:
                continue
            if old_end > current_end:
                replaced_current_keys.add(current_key)
            else:
                replaced_old_keys.add(old_key)
    return {
        key: value
        for values, replaced_keys in (
            (old_name_values, replaced_old_keys),
            (current_name_values, replaced_current_keys),
        )
        for key, value in values.items()
        if key not in replaced_keys
    }


def with_current_parameter_names(
    country_id: SupportedCountryId, policy_json: Mapping[str, object]
) -> dict[str, object]:
    """Return a v1 policy's values keyed by each parameter's current name.

    A UK policy that sets one parameter under its old and its current name has
    their period objects merged (``_merged_period_values``); raise
    ConflictingParameterSpellingsError, naming both, when they can't be. The
    values themselves are left as they are. A policy that names no old path is
    returned equal to the one given.
    """
    renamed: dict[str, object] = {}
    for parameter_name, period_values in policy_json.items():
        current_name = canonical_parameter_name(country_id, parameter_name)
        if current_name not in renamed:
            renamed[current_name] = period_values
            continue
        old_name_values, current_name_values = (
            (renamed[current_name], period_values)
            if parameter_name == current_name
            else (period_values, renamed[current_name])
        )
        merged = _merged_period_values(old_name_values, current_name_values)
        if merged is None:
            old_name = next(
                name
                for name in policy_json
                if name != current_name
                and canonical_parameter_name(country_id, name) == current_name
            )
            raise ConflictingParameterSpellingsError(old_name, current_name)
        renamed[current_name] = merged
    return renamed


def split_legacy_policy_json(
    country_id: SupportedCountryId, policy_json: Mapping[str, object]
) -> LegacyPolicySplit:
    """Split a v1 policy's values into the policy's and the dynamic's.

    Each parameter path is first given its current name
    (``with_current_parameter_names``, which raises
    ConflictingParameterSpellingsError when a policy's two names for one
    parameter disagree). The values themselves are left as they are, for the
    translation to check.
    """
    renamed = with_current_parameter_names(country_id, policy_json)
    return LegacyPolicySplit(
        policy_values={
            name: values
            for name, values in renamed.items()
            if not is_dynamic_parameter(country_id, name)
        },
        dynamic_values={
            name: values
            for name, values in renamed.items()
            if is_dynamic_parameter(country_id, name)
        },
    )
