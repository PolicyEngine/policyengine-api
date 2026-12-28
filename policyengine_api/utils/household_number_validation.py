"""Check that a household's number inputs are numbers.

A number variable takes a JSON number, a boolean or null. It also takes text
that is exactly one written number of at most 100 characters, such as
``"1200"`` or ``"-1.5e3"``, and the two infinities as this API writes them.
Any other text is an input error. Enum, string, date and boolean variables keep
the text they are given.

``find_unreadable_numbers`` reports the problems in a household to the caller.
``read_number_inputs`` applies the same rule to the household the country model
receives, whichever route it came from, and replaces number text with the
number it writes. ``find_refused_texts`` and ``find_refused_stored_texts``
apply it to the households another service calculates.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NoReturn, Protocol

from policyengine_core.errors import SituationParsingError

if TYPE_CHECKING:
    from collections.abc import Mapping

    from policyengine_core.taxbenefitsystems import TaxBenefitSystem

NUMBER_REQUIREMENT = "a number"

_AXES_KEY = "axes"
# The axis fields that hold text: a variable's name and a period.
_AXIS_TEXT_FIELDS = frozenset({"name", "period"})
# The axis fields that hold numbers. policyengine-core reads no other field, so
# any other is left as it was given.
_AXIS_NUMBER_FIELDS = frozenset({"min", "max", "count", "index"})
# The key under which a stored v2 household holds its SPM selection.
_STORED_SPM_KEY = "spm"
_LONGEST_NUMBER_TEXT = 100
_INTEGER_TEXT = re.compile(r"[+-]?[0-9]+")
_NUMBER_TEXT = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_WRITTEN_INFINITIES = {"Infinity": math.inf, "-Infinity": -math.inf}
_NUMBER_VALUE_TYPES = frozenset({"float", "int"})
# The variable types, by name, whose values may be text.
_TEXT_VALUE_TYPES = frozenset({"Enum", "str", "date", "bool"})

# The keys and list positions that lead to a value.
Path = tuple[str, ...]


class NumberInputError(SituationParsingError):
    """A household value can't be read: text in the wrong place, or a wrong total.

    policyengine-core's error reads a key that is all digits, such as a year,
    as a list position. This one names where the value is as it was given.
    """

    def __init__(self, path: Path, message: str) -> None:
        """Say what is wrong with the value at ``path``."""
        self.error = {".".join(path): message}
        self.code = None
        Exception.__init__(self, str(self.error))


class HouseholdReader(Protocol):
    """What to do with the texts in a household."""

    def read_text(self, name: str, text: str, path: Path) -> object:
        """Read a variable's text, returning what replaces it."""
        ...

    def refuse_shape(self, path: Path, requirement: str) -> None:
        """Take note of text where the household needs an object or a list."""
        ...


@dataclass(frozen=True)
class UnreadableNumberInput:
    """One household value that is text where it can't be.

    ``requirement`` is what the value must be: a number, unless the text stands
    where the household needs an object or a list.
    """

    name: str
    path: str
    requirement: str = NUMBER_REQUIREMENT

    @property
    def message(self) -> str:
        """A one-sentence, user-facing description of the problem and where it is."""
        if self.requirement == NUMBER_REQUIREMENT:
            return f"Value at `{self.path}` must be a number, but it is text."
        return f"Value at `{self.path}` must be {self.requirement}."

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
    axes to ``find_invalid_axes``, and records that aren't objects to
    ``read_number_inputs``.
    """
    if not isinstance(household, dict):
        return []
    names = HouseholdNames.from_metadata(metadata)
    unreadable = _UnreadableNumbers(names)
    _replace_number_texts(household, names, unreadable)
    return unreadable.inputs


def find_refused_texts(
    household: dict, system: TaxBenefitSystem
) -> list[UnreadableNumberInput]:
    """Return each text ``read_number_inputs`` would refuse, changing nothing."""
    refused = _RefusedTexts()
    _replace_number_texts(household, HouseholdNames.from_system(system), refused)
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
            _check_shape(records, "a list", refused, (collection,))
            continue
        for record in records:
            _replace_record_texts(
                record["values"],
                frozenset(),
                names,
                refused,
                (collection, str(record["id"])),
            )
    return refused.inputs


class _UnreadableNumbers:
    """Collects each text a number variable has that does not write one number."""

    def __init__(self, names: HouseholdNames) -> None:
        self.names = names
        self.inputs: list[UnreadableNumberInput] = []

    def read_text(self, name: str, text: str, path: Path) -> object:
        if (
            self.names.value_types.get(name) in _NUMBER_VALUE_TYPES
            and parse_number_text(text) is None
        ):
            self.inputs.append(
                UnreadableNumberInput(name=name, path=_household_path(path))
            )
        return text

    def refuse_shape(self, path: Path, requirement: str) -> None:
        """Leave it to the engine's own reading, which refuses the household."""


class _RefusedTexts:
    """Collects each text that does not write one number."""

    def __init__(self) -> None:
        self.inputs: list[UnreadableNumberInput] = []

    def read_text(self, name: str, text: str, path: Path) -> object:
        if parse_number_text(text) is None:
            self.inputs.append(
                UnreadableNumberInput(name=name, path=_household_path(path))
            )
        return text

    def refuse_shape(self, path: Path, requirement: str) -> None:
        self.inputs.append(
            UnreadableNumberInput(
                name="", path=_household_path(path), requirement=requirement
            )
        )


class _NumberReader:
    """Reads each text as the number it writes, refusing any other."""

    def read_text(self, name: str, text: str, path: Path) -> int | float:  # noqa: ARG002  # HouseholdReader's signature
        number = parse_number_text(text)
        if number is None:
            message = f"Expected {NUMBER_REQUIREMENT}, not text."
            raise NumberInputError(path, message)
        return number

    def refuse_shape(self, path: Path, requirement: str) -> NoReturn:
        raise NumberInputError(path, f"Expected {requirement}.")


def _household_path(path: Path) -> str:
    return ".".join(("household", *path))


def read_number_inputs(household: dict, system: TaxBenefitSystem) -> dict:
    """Return the household with every number input as a number.

    ``household`` is not changed. Text is refused under every name not known to
    take it, one the model lacks included, and the ``NumberInputError``
    raised says where it is. So is text in an axis's number fields
    that isn't a number.
    """
    return _replace_number_texts(
        household, HouseholdNames.from_system(system), _NumberReader()
    )


def _replace_number_texts(
    household: dict, names: HouseholdNames, reader: HouseholdReader
) -> dict:
    """Return a copy with the ``reader``'s result for each text no variable takes.

    The keys are read as policyengine-core reads them: ``axes``, an entity's
    plural holding named records, an entity's singular holding one record, or
    else a variable.
    """
    result: dict = {}
    for key, value in household.items():
        path = (key,)
        if key == _AXES_KEY:
            _check_axis_texts(value, reader, path)
            result[key] = value
        elif key in names.roles_by_plural and not isinstance(value, dict):
            _check_shape(value, "an object", reader, path)
            result[key] = value
        elif key in names.roles_by_plural:
            roles = names.roles_by_plural[key]
            result[key] = {
                entity_id: _replace_record_texts(
                    record, roles, names, reader, (*path, entity_id)
                )
                for entity_id, record in value.items()
            }
        elif key in names.roles_by_singular:
            result[key] = _replace_record_texts(
                value, names.roles_by_singular[key], names, reader, path
            )
        else:
            result[key] = _replace_variable_texts(key, value, names, reader, path)
    return result


def _check_axis_texts(value: object, reader: HouseholdReader, path: Path) -> None:
    """Read the text in each axis's number fields, leaving names and periods.

    What it reads is not replaced: ``find_invalid_axes`` says which fields must
    be JSON numbers.
    """
    if isinstance(value, dict):
        for field, item in value.items():
            if field in _AXIS_NUMBER_FIELDS or (
                field in _AXIS_TEXT_FIELDS and not isinstance(item, str)
            ):
                # An axis field's name is not a variable's, even when it matches one.
                _replace_texts("", item, reader, (*path, str(field)))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _check_axis_texts(item, reader, (*path, str(index)))
    elif isinstance(value, str):
        reader.read_text("", value, path)


def _replace_record_texts(
    record: object,
    roles: frozenset[str],
    names: HouseholdNames,
    reader: HouseholdReader,
    path: Path,
) -> object:
    """Read one entity's variables, leaving its membership lists alone."""
    if not isinstance(record, dict):
        _check_shape(record, "an object", reader, path)
        return record
    return {
        name: value
        if name in roles
        else _replace_variable_texts(name, value, names, reader, (*path, name))
        for name, value in record.items()
    }


def _check_shape(
    value: object, requirement: str, reader: HouseholdReader, path: Path
) -> None:
    """Refuse text where the household needs an object or a list.

    The engine refuses any other value that isn't one.
    """
    if _holds_text(value):
        reader.refuse_shape(path, requirement)


def _holds_text(value: object) -> bool:
    if isinstance(value, dict):
        return any(_holds_text(item) for item in value.values())
    if isinstance(value, list):
        return any(_holds_text(item) for item in value)
    return isinstance(value, str)


def _replace_variable_texts(
    name: str,
    value: object,
    names: HouseholdNames,
    reader: HouseholdReader,
    path: Path,
) -> object:
    if names.takes_text(name):
        return value
    return _replace_texts(name, value, reader, path)


def _replace_texts(
    name: str, value: object, reader: HouseholdReader, path: Path
) -> object:
    """Read every text in a value, by period and in lists."""
    if isinstance(value, str):
        return reader.read_text(name, value, path)
    if isinstance(value, dict):
        return {
            key: _replace_texts(name, item, reader, (*path, str(key)))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            _replace_texts(name, item, reader, (*path, str(index)))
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
