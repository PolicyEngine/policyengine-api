"""Give policyengine-core a household's inputs by the period each key names.

A period can be written several ways (``"2026"`` and ``"year:2026"``), and a
variable defined per month takes a yearly value. policyengine-core loses an
input when two entities write one period differently, and mixes up entities when
one sends months and another a year (PolicyEngine/policyengine-core#810 and
#811). ``normalize_household_periods`` rewrites the household so neither can
happen.

``find_future_refusals`` returns a warning for each input the API accepts today
but will refuse in a later release.

policyengine-household-api follows the same rules, agreed in its issue #1720.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from typing import TYPE_CHECKING, Any

import numpy as np
from policyengine_core.periods import period as parse_period

from policyengine_api.utils.household_number_validation import (
    NumberInputError,
    parse_number_text,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from policyengine_core.periods import Period
    from policyengine_core.taxbenefitsystems import TaxBenefitSystem
    from policyengine_core.variables import Variable

# Callers round each month to the cent, so twelve of them can be half a cent
# each away from the annual total.
_ANNUAL_TOTAL_TOLERANCE = Decimal("0.06")
_LARGEST_FLOAT = float(np.finfo(np.float32).max)
_ACCEPTED_KEYS = {
    "year": 'a calendar year, such as "2026"',
    "month": 'a calendar month, such as "2026-01", or a calendar year',
    "day": 'a day, such as "2026-01-15"',
    "eternity": '"ETERNITY" or one calendar year',
}


@dataclass(frozen=True)
class _VariableSlot:
    """One entity's values of one variable, by period key.

    ``periods`` is the household's own dictionary.
    """

    path: tuple[str, ...]
    variable: Variable
    periods: dict[str, Any]

    @property
    def location(self) -> str:
        return ".".join(("household", *self.path))

    def inputs(self) -> Iterator[tuple[str, Period | None, Any]]:
        """Yield each key, its period and its value, without output requests."""
        for key, value in self.periods.items():
            if value is not None:
                yield key, _read_period(key), value

    def inputs_by_period(self) -> dict[str, Any]:
        """Return the inputs under core's name for each period.

        Of two values for one period the later is kept. A key that names no
        period is left for core to refuse.
        """
        return {
            key if period is None else str(period): value
            for key, period, value in self.inputs()
        }


def normalize_household_periods(
    household: dict[str, Any], system: TaxBenefitSystem
) -> dict[str, Any]:
    """Return the household with its inputs keyed as core reads them.

    ``household`` is not changed. Every input's key becomes core's own name for
    its period. Where any entity gives a variable both months and years, each
    yearly value also becomes one value per month: a total is shared across the
    months without a value of their own, and any other value is copied to them.

    Raises a ``SituationParsingError`` when twelve monthly values don't add up
    to the yearly total beside them.
    """
    normalized = _copy_dictionaries(household)
    slots_by_variable = defaultdict(list)
    for slot in _walk_slots(normalized, system):
        slots_by_variable[slot.variable.name].append(slot)
    scanned = _variables_scanned_by_year(household)
    for name, slots in slots_by_variable.items():
        spreads = name not in scanned and _mixes_months_and_years(slots)
        for slot in slots:
            inputs = slot.inputs_by_period()
            if spreads:
                inputs = _spread_years(inputs, slot)
            requested = [key for key, value in slot.periods.items() if value is None]
            slot.periods.clear()
            slot.periods.update(inputs)
            for key in requested:
                slot.periods.setdefault(key, None)
    return normalized


def find_future_refusals(
    household: dict[str, Any], system: TaxBenefitSystem
) -> list[str]:
    """Return a warning for each input or output a later release will refuse."""
    return [
        f"`{location}` {problem} This request was calculated, but it will be "
        "refused in a later release."
        for slot in _walk_slots(household, system)
        for location, problem in (
            *_period_problems(slot),
            *_repeated_period_problems(slot),
            *_number_problems(slot),
        )
    ]


@lru_cache(maxsize=4096)
def _read_period(key: str) -> Period | None:
    """Return the period a key names, or None if it doesn't name one."""
    try:
        return parse_period(key)
    except (TypeError, ValueError):
        return None


def _is_calendar_period(period: Period) -> bool:
    """Whether a period is one calendar year, one calendar month or one day."""
    if period.unit == "eternity" or period.size != 1:
        return False
    if period.unit != "day" and period.start.day != 1:
        return False
    return bool(period.unit != "year" or period.start.month == 1)


def _is_calendar_year(period: Period | None) -> bool:
    return period is not None and period.unit == "year" and _is_calendar_period(period)


def _month_keys(year: int) -> list[str]:
    return [f"{year:04d}-{month:02d}" for month in range(1, 13)]


def _copy_dictionaries(dictionary: dict[str, Any]) -> dict[str, Any]:
    """Copy nested dictionaries, sharing everything else they hold."""
    return {
        key: _copy_dictionaries(value) if isinstance(value, dict) else value
        for key, value in dictionary.items()
    }


def _walk_slots(
    household: dict[str, Any], system: TaxBenefitSystem
) -> Iterator[_VariableSlot]:
    """Yield each variable's values, wherever policyengine-core reads one.

    A household holds named records under an entity's plural, one record under
    its singular, or a variable itself. A value that isn't an object is left
    for core to read.
    """
    plurals = {entity.plural for entity in system.entities}
    singulars = {entity.key for entity in system.entities}
    for key, value in household.items():
        if not isinstance(value, dict):
            continue
        records: dict[tuple[str, ...], Any] = {(): {key: value}}
        if key in plurals:
            records = {(key, entity_id): record for entity_id, record in value.items()}
        elif key in singulars:
            records = {(key,): value}
        for path, record in records.items():
            if not isinstance(record, dict):
                continue
            for name, periods in record.items():
                variable = system.variables.get(name)
                if variable is not None and isinstance(periods, dict):
                    yield _VariableSlot((*path, name), variable, periods)


def _variables_scanned_by_year(household: dict[str, Any]) -> set[str]:
    """Return the variables whose yearly values an axis replaces.

    Core shares or copies each scanned value itself, and refuses months beside
    them.
    """
    axes = household.get("axes")
    names = set()
    for entry in axes if isinstance(axes, list) else ():
        for axis in entry if isinstance(entry, list) else (entry,):
            if not isinstance(axis, dict):
                continue
            period = _read_period(str(axis.get("period")))
            if period is None or period.unit == "year":
                names.add(str(axis.get("name")))
    return names


def _mixes_months_and_years(slots: list[_VariableSlot]) -> bool:
    if slots[0].variable.definition_period != "month":
        return False
    units = {
        period.unit
        for slot in slots
        for _, period, _ in slot.inputs()
        if period is not None
    }
    return {"month", "year"} <= units


def _is_number_variable(variable: Variable) -> bool:
    return variable.value_type in (int, float)


def _is_shared_across_months(variable: Variable) -> bool:
    """Whether a yearly value is a total to share, not a value to copy."""
    rule = variable.set_input
    return _is_number_variable(variable) and (
        rule is None or rule.__name__ == "set_input_divide_by_period"
    )


def _is_copied_to_months(variable: Variable) -> bool:
    """Whether every month takes the yearly value itself."""
    rule = variable.set_input
    if rule is None:
        return not _is_number_variable(variable)
    return bool(rule.__name__ == "set_input_dispatch_by_period")


def _spread_years(inputs: dict[str, Any], slot: _VariableSlot) -> dict[str, Any]:
    """Replace each calendar year's value with monthly values.

    A variable with a rule of its own for yearly values keeps them for it.
    """
    is_shared = _is_shared_across_months(slot.variable)
    if not is_shared and not _is_copied_to_months(slot.variable):
        return inputs
    spread = dict(inputs)
    for key, annual_value in inputs.items():
        period = _read_period(key)
        if period is None or not _is_calendar_year(period):
            continue
        del spread[key]
        month_keys = _month_keys(period.start.year)
        unset = [month for month in month_keys if month not in inputs]
        value = annual_value
        if is_shared:
            explicit = [inputs[month] for month in month_keys if month in inputs]
            value = _monthly_share(annual_value, explicit, len(unset), slot, key)
        spread.update(dict.fromkeys(unset, value))
    return spread


def _monthly_share(
    annual_value: object,
    explicit: list[object],
    unset_count: int,
    slot: _VariableSlot,
    key: str,
) -> object:
    """Return what each month without a value takes of the year's total."""
    if not all(_is_finite_number(value) for value in (annual_value, *explicit)):
        # Core stores an infinity, and refuses what isn't a number.
        return annual_value
    explicit_total = sum(map(_decimal, explicit))
    remainder = _decimal(annual_value) - explicit_total
    if unset_count:
        return float(remainder / unset_count)
    if abs(remainder) > _ANNUAL_TOTAL_TOLERANCE:
        message = (
            f"The monthly values add up to {explicit_total}, not to the yearly "
            f"value {annual_value}."
        )
        raise NumberInputError((*slot.path, key), message)
    return 0.0


def _as_number(value: object) -> int | float | None:
    """Return the number a value writes, or None for any other value."""
    if isinstance(value, str):
        return parse_number_text(value)
    return value if isinstance(value, (int, float)) else None


def _is_finite_number(value: object) -> bool:
    number = _as_number(value)
    return number is not None and math.isfinite(number)


def _decimal(value: object) -> Decimal:
    """Return the decimal number a value was written as."""
    number = _as_number(value)
    return Decimal(int(number) if isinstance(number, bool) else str(number))


def _period_problems(slot: _VariableSlot) -> Iterator[tuple[str, str]]:
    variable = slot.variable
    unit = variable.definition_period
    for key, value in slot.periods.items():
        period = _read_period(key)
        if period is None:
            continue
        location = f"{slot.location}.{key}"
        if value is not None and not _takes_input_period(variable, period):
            yield (
                location,
                f"isn't a period `{variable.name}` takes, so its value may not "
                f"count for the calendar year. Use {_ACCEPTED_KEYS[unit]}.",
            )
        elif value is None and not _gives_output_period(variable, period):
            yield (
                location,
                f"asks for a period `{variable.name}` doesn't give: it is "
                f"defined per {unit}. Ask for a calendar year or a calendar "
                "month.",
            )


def _takes_input_period(variable: Variable, period: Period) -> bool:
    if variable.definition_period == "eternity":
        return period.unit == "eternity" or _is_calendar_year(period)
    units = {
        "year": ("year",),
        "month": ("month", "year"),
        "day": ("day",),
    }[variable.definition_period]
    return period.unit in units and _is_calendar_period(period)


def _gives_output_period(variable: Variable, period: Period) -> bool:
    """Whether a variable can be calculated for a period.

    A variable defined per month adds up its months over any run of them, such
    as a fiscal year. One defined per year has no inputs for other
    twelve-month periods.
    """
    if variable.definition_period == "year":
        return period.unit in ("year", "month") and _is_calendar_period(period)
    if variable.definition_period == "month":
        return period.unit in ("year", "month") and period.size >= 1
    return True


def _repeated_period_problems(slot: _VariableSlot) -> Iterator[tuple[str, str]]:
    values_by_period = defaultdict(list)
    is_eternal = slot.variable.definition_period == "eternity"
    for key, period, value in slot.inputs():
        name = "ETERNITY" if is_eternal else str(period or key)
        values_by_period[name].append((key, value))
    for keyed_values in values_by_period.values():
        *earlier, (last_key, last_value) = keyed_values
        others = [
            key
            for key, value in earlier
            if not _same_value(slot.variable, value, last_value)
        ]
        if others:
            spellings = ", ".join(f"`{key}`" for key in (*others, last_key))
            yield (
                slot.location,
                f"has different values for one period, under {spellings}. The "
                f"value under `{last_key}` was used.",
            )


def _same_value(variable: Variable, first: object, second: object) -> bool:
    if _is_number_variable(variable):
        return _as_number(first) == _as_number(second)
    return bool(first == second)


def _number_problems(slot: _VariableSlot) -> Iterator[tuple[str, str]]:
    if not _is_number_variable(slot.variable):
        return
    for key, _, value in slot.inputs():
        location = f"{slot.location}.{key}"
        if isinstance(value, bool):
            yield location, "must be a number, but it is true or false."
            continue
        # The API writes infinities as text, and takes them back.
        if not _is_finite_number(value):
            continue
        number = _as_number(value) or 0
        if slot.variable.value_type is int:
            if number != int(number):
                yield (
                    location,
                    "must be a whole number. Its decimal part was dropped.",
                )
        elif abs(number) > _LARGEST_FLOAT:
            yield location, "is too large for the model to store."
