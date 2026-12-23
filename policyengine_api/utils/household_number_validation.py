"""Check that a household's number inputs are numbers.

A number variable takes a JSON number, a boolean or null. It also takes text
that is exactly one written number, such as ``"1200"`` or ``"-1.5e3"``, and the
two infinities as this API writes them. Any other text is an input error.
Enum, string, date and boolean variables keep the text they are given.

``find_unreadable_numbers`` reports the problems in a household to the caller.
``read_number_inputs`` applies the same rule to the household the country model
receives, whichever route it came from, and replaces number text with the
number it writes. ``find_refused_texts`` and ``find_refused_stored_texts``
apply it to the households another service calculates.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from policyengine_core.errors import SituationParsingError

if TYPE_CHECKING:
    from policyengine_core.taxbenefitsystems import TaxBenefitSystem

NUMBER_REQUIREMENT = "a number"

_AXES_KEY = "axes"
# The axis fields that hold text: a variable's name and a period.
_AXIS_TEXT_FIELDS = frozenset({"name", "period"})
# The key under which a stored v2 household holds its SPM selection.
_STORED_SPM_KEY = "spm"
_LONGEST_NUMBER_TEXT = 64
_INTEGER_TEXT = re.compile(r"[+-]?[0-9]+")
_NUMBER_TEXT = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_WRITTEN_INFINITIES = {"Infinity": math.inf, "-Infinity": -math.inf}
_NUMBER_VALUE_TYPES = frozenset({"float", "int"})
# The variable types, by name, whose values may be text.
_TEXT_VALUE_TYPES = frozenset({"Enum", "str", "date", "bool"})

# The keys and list positions that lead to a value.
Path = tuple[str, ...]
# Reads the text a variable has at a path, returning what replaces it.
TextReader = Callable[[str, str, Path], object]


@dataclass(frozen=True)
class UnreadableNumberInput:
    """One household value that must be a number and is other text."""

    name: str
    path: str

    @property
    def message(self) -> str:
        """A one-sentence, user-facing description of the problem and where it is."""
        return f"Value at `{self.path}` must be {NUMBER_REQUIREMENT}, but it is text."

    def to_dict(self) -> dict:
        """Return the JSON error entry, with the keys of an unrecognized input's."""
        return {
            "type": "household_value",
            "name": self.name,
            "path": self.path,
            "message": self.message,
        }


@dataclass(frozen=True)
class HouseholdNames:
    """The names a household's keys can have, and each variable's type.

    ``roles_by_plural`` and ``roles_by_singular`` give each entity's membership
    keys under its two names. ``value_types`` gives each variable's type name.
    """

    roles_by_plural: Mapping[str, frozenset[str]]
    roles_by_singular: Mapping[str, frozenset[str]]
    value_types: Mapping[str, str | None]

    @classmethod
    def from_metadata(cls, metadata: Mapping[str, Any]) -> HouseholdNames:
        """Read the names from a country's metadata document."""
        entities = metadata.get("entities", {})
        roles = {
            entity_key: frozenset(
                role.get("plural") or role_key
                for role_key, role in entity.get("roles", {}).items()
            )
            for entity_key, entity in entities.items()
        }
        return cls(
            roles_by_plural={
                entity.get("plural"): roles[entity_key]
                for entity_key, entity in entities.items()
            },
            roles_by_singular=roles,
            value_types={
                name: variable.get("valueType")
                for name, variable in metadata.get("variables", {}).items()
            },
        )

    @classmethod
    def from_system(cls, system: TaxBenefitSystem) -> HouseholdNames:
        """Read the names from a country model."""
        roles = {
            entity.key: frozenset(
                role.plural or role.key for role in getattr(entity, "roles", ())
            )
            for entity in system.entities
        }
        return cls(
            roles_by_plural={
                entity.plural: roles[entity.key] for entity in system.entities
            },
            roles_by_singular=roles,
            value_types={
                name: variable.value_type.__name__
                for name, variable in system.variables.items()
            },
        )

    def takes_text(self, variable_name: str) -> bool:
        """Whether a variable is known to take text."""
        return self.value_types.get(variable_name) in _TEXT_VALUE_TYPES


def find_unreadable_numbers(
    household: object,
    metadata: Mapping[str, Any],
) -> list[UnreadableNumberInput]:
    """Return each value of a number variable that is text and not one number.

    Names the model lacks are left to ``find_unrecognized_household_inputs``,
    and axes to ``find_invalid_axes``.
    """
    if not isinstance(household, dict):
        return []
    names = HouseholdNames.from_metadata(metadata)
    unreadable: list[UnreadableNumberInput] = []

    def report(name: str, text: str, path: Path) -> object:
        if (
            names.value_types.get(name) in _NUMBER_VALUE_TYPES
            and parse_number_text(text) is None
        ):
            unreadable.append(
                UnreadableNumberInput(name=name, path=".".join(("household", *path)))
            )
        return text

    _replace_number_texts(household, names, report)
    return unreadable


def find_refused_texts(
    household: dict, system: TaxBenefitSystem
) -> list[UnreadableNumberInput]:
    """Return each text ``read_number_inputs`` would refuse, changing nothing."""
    refused = _RefusedTexts()
    _replace_number_texts(
        household, HouseholdNames.from_system(system), refused.read_text
    )
    return refused.inputs


def find_refused_stored_texts(
    household_data: Mapping[str, Any], system: TaxBenefitSystem
) -> list[UnreadableNumberInput]:
    """Return each text a stored v2 household may not hold.

    Each collection is a list of records, with an ``id`` and its variables
    under ``values``; no other text is expected in one. The SPM selection
    holds no variable.
    """
    names = HouseholdNames.from_system(system)
    refused = _RefusedTexts()
    for collection, records in household_data.items():
        if collection == _STORED_SPM_KEY:
            continue
        if not isinstance(records, list):
            _replace_texts("", records, refused.read_text, (collection,))
            continue
        for record in records:
            _replace_record_texts(
                record["values"],
                frozenset(),
                names,
                refused.read_text,
                (collection, str(record["id"])),
            )
    return refused.inputs


class _RefusedTexts:
    """Collects each text that does not write one number."""

    def __init__(self) -> None:
        self.inputs: list[UnreadableNumberInput] = []

    def read_text(self, name: str, text: str, path: Path) -> object:
        if parse_number_text(text) is None:
            self.inputs.append(
                UnreadableNumberInput(name=name, path=".".join(("household", *path)))
            )
        return text


def read_number_inputs(household: dict, system: TaxBenefitSystem) -> dict:
    """Return the household with every number input as a number.

    ``household`` is not changed. Text is refused under every name not known to
    take it, one the model lacks included, and the ``SituationParsingError``
    raised says where it is. So is text in an axis, other than its variable's
    name and its period.
    """
    return _replace_number_texts(
        household, HouseholdNames.from_system(system), _read_number
    )


def _read_number(name: str, text: str, path: Path) -> int | float:  # noqa: ARG001  # TextReader's signature
    number = parse_number_text(text)
    if number is None:
        raise SituationParsingError(path, f"Expected {NUMBER_REQUIREMENT}, not text.")
    return number


def _replace_number_texts(
    household: dict, names: HouseholdNames, read_text: TextReader
) -> dict:
    """Return a copy with ``read_text``'s result for each text no variable takes.

    The keys are read as policyengine-core reads them: ``axes``, an entity's
    plural holding named records, an entity's singular holding one record, or
    else a variable.
    """
    result: dict = {}
    for key, value in household.items():
        path = (key,)
        if key == _AXES_KEY:
            _check_axis_texts(value, read_text, path)
            result[key] = value
        elif key in names.roles_by_plural and isinstance(value, dict):
            roles = names.roles_by_plural[key]
            result[key] = {
                entity_id: _replace_record_texts(
                    record, roles, names, read_text, (*path, entity_id)
                )
                for entity_id, record in value.items()
            }
        elif key in names.roles_by_singular:
            result[key] = _replace_record_texts(
                value, names.roles_by_singular[key], names, read_text, path
            )
        else:
            result[key] = _replace_variable_texts(key, value, names, read_text, path)
    return result


def _check_axis_texts(value: object, read_text: TextReader, path: Path) -> None:
    """Read every text in the axes but each axis's variable name and period.

    What it reads is not replaced: ``find_invalid_axes`` says which fields must
    be JSON numbers.
    """
    if isinstance(value, dict):
        for field, item in value.items():
            if field not in _AXIS_TEXT_FIELDS or not isinstance(item, str):
                _check_axis_texts(item, read_text, (*path, str(field)))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _check_axis_texts(item, read_text, (*path, str(index)))
    elif isinstance(value, str):
        # An axis field's name is not a variable's, even when it matches one.
        read_text("", value, path)


def _replace_record_texts(
    record: object,
    roles: frozenset[str],
    names: HouseholdNames,
    read_text: TextReader,
    path: Path,
) -> object:
    """Read one entity's variables, leaving its membership lists alone."""
    if not isinstance(record, dict):
        # The record's name is not a variable's, even when it matches one.
        return _replace_texts("", record, read_text, path)
    return {
        name: value
        if name in roles
        else _replace_variable_texts(name, value, names, read_text, (*path, name))
        for name, value in record.items()
    }


def _replace_variable_texts(
    name: str,
    value: object,
    names: HouseholdNames,
    read_text: TextReader,
    path: Path,
) -> object:
    if names.takes_text(name):
        return value
    return _replace_texts(name, value, read_text, path)


def _replace_texts(
    name: str, value: object, read_text: TextReader, path: Path
) -> object:
    """Read every text in a value, by period and in lists."""
    if isinstance(value, str):
        return read_text(name, value, path)
    if isinstance(value, dict):
        return {
            key: _replace_texts(name, item, read_text, (*path, str(key)))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            _replace_texts(name, item, read_text, (*path, str(index)))
            for index, item in enumerate(value)
        ]
    return value


def parse_number_text(text: str) -> int | float | None:
    """Return the number that ``text`` writes, or None when it isn't just one."""
    if text in _WRITTEN_INFINITIES:
        return _WRITTEN_INFINITIES[text]
    if len(text) > _LONGEST_NUMBER_TEXT:
        return None
    written = text.strip(" ")
    if _INTEGER_TEXT.fullmatch(written):
        return int(written)
    if not _NUMBER_TEXT.fullmatch(written):
        return None
    number = float(written)
    return number if math.isfinite(number) else None
