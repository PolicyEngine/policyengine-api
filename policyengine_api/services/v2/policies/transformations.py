"""Pure representation transformations for v2 policy operations."""

from __future__ import annotations

import hashlib
import json
from dataclasses import fields as dataclass_fields
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from policyengine_core.periods import (  # type: ignore[import-untyped]
    period as parse_policyengine_period,
)

from policyengine_api.dynamic_parameters import (
    ConflictingParameterSpellingsError,
    LegacyPolicySplit,
    canonical_parameter_name,
    split_legacy_policy_json,
)
from policyengine_api.services.v2.policies.types import (
    CanonicalPolicyContent,
    CheckedPolicyRead,
    LegacyPolicySnapshot,
    LegacyPolicyTranslation,
    LegacyPolicyTranslationReason,
    PolicyCreationInput,
    PolicyPage,
    PolicyParameterValueInput,
    PolicyParameterValueRead,
    PolicyRead,
    ResolvedPolicyCreationInput,
)
from policyengine_api.services.v2.policies.validators import (
    MAXIMUM_POLICY_PARAMETER_VALUES,
    LegacyPolicyTranslationError,
    ParameterNamesConflictError,
    parameters_missing_from_model,
    validate_policy_catalog,
)

if TYPE_CHECKING:
    from collections.abc import Container, Iterable, Mapping
    from uuid import UUID

    from policyengine_api.data.v2.catalog.catalog_selection_validation import (
        SelectedCatalog,
    )
    from policyengine_api.data.v2.models import (
        DynamicParameter,
        Parameter,
        ParameterValue,
        Policy,
        TaxBenefitModelVersion,
    )
    from policyengine_api.supported_countries import SupportedCountryId

POLICY_CANONICALIZATION_VERSION = 1
# A v1 date-range period key is "start.end": two dates joined by one dot.
LEGACY_DATE_RANGE_PART_COUNT = 2


def _canonical_number(value: float) -> str:
    number = Decimal(str(value))
    if number.is_zero():
        return "0"
    rendered = format(number, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered


def canonical_json(
    value: Any,  # noqa: ANN401  # exact type() dispatch that mypy cannot narrow
) -> str:
    """Render a JSON value the one way a policy's content hash covers it.

    Equal numbers are written alike, ``1`` and ``1.0`` too, and keys are sorted.
    """
    if value is None:
        return "null"
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) in {int, float}:
        return _canonical_number(value)
    if type(value) is str:
        return json.dumps(value, ensure_ascii=True, allow_nan=False)
    if type(value) is list:
        return "[" + ",".join(canonical_json(item) for item in value) + "]"
    if type(value) is dict:
        members = (
            f"{json.dumps(key, ensure_ascii=True)}:{canonical_json(value[key])}"
            for key in sorted(value)
        )
        return "{" + ",".join(members) + "}"
    msg = "canonical policy content contains a non-JSON value"
    raise TypeError(msg)


def canonical_utc_datetime(value: datetime) -> str:
    """Render a datetime in UTC with microseconds and a ``Z`` suffix, as hashed."""
    utc_value = value.astimezone(UTC)
    return utc_value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def canonical_policy_document(policy_input: ResolvedPolicyCreationInput) -> bytes:
    """Serialize a resolved policy to the canonical bytes that its content hash covers.

    Values are sorted by parameter id and dates, and keys are sorted, so the same
    policy always yields the same bytes regardless of input order.
    """
    parameter_values = sorted(
        policy_input.parameter_values,
        key=lambda value: (
            str(value.parameter_id),
            canonical_utc_datetime(value.start_date),
            "" if value.end_date is None else canonical_utc_datetime(value.end_date),
        ),
    )
    document = {
        "canonicalization_version": POLICY_CANONICALIZATION_VERSION,
        "country_id": policy_input.country_id,
        "tax_benefit_model_id": str(policy_input.tax_benefit_model_id),
        "tax_benefit_model_version_id": str(policy_input.tax_benefit_model_version_id),
        "parameter_values": [
            {
                "parameter_id": str(value.parameter_id),
                "value": value.value,
                "start_date": canonical_utc_datetime(value.start_date),
                "end_date": (
                    None
                    if value.end_date is None
                    else canonical_utc_datetime(value.end_date)
                ),
            }
            for value in parameter_values
        ],
    }
    return canonical_json(document).encode("ascii")


def canonicalize_policy(
    policy_input: ResolvedPolicyCreationInput,
) -> CanonicalPolicyContent:
    """Return the canonical bytes, SHA-256 hash and canonicalization version."""
    document = canonical_policy_document(policy_input)
    return CanonicalPolicyContent(
        version=POLICY_CANONICALIZATION_VERSION,
        document=document,
        content_hash=hashlib.sha256(document).hexdigest(),
    )


def stored_policy_creation_input(
    policy: Policy,
    model_version: TaxBenefitModelVersion,
    values: list[ParameterValue],
) -> ResolvedPolicyCreationInput:
    """Rebuild a stored policy's input to compare its canonical bytes.

    A dynamic's is ``dynamics.transformations.stored_dynamic_creation_input``.
    """
    return ResolvedPolicyCreationInput.model_validate(
        {
            "country_id": policy.country_id,
            "tax_benefit_model_id": policy.tax_benefit_model_id,
            "tax_benefit_model_version_id": policy.tax_benefit_model_version_id,
            "policyengine_version": model_version.version,
            "parameter_values": [
                {
                    "parameter_id": value.parameter_id,
                    "value": value.value_json,
                    "start_date": value.start_date,
                    "end_date": value.end_date,
                }
                for value in values
            ],
        }
    )


def current_names_of_old_parameters(
    country_id: SupportedCountryId, parameter_names: Iterable[str]
) -> set[str]:
    """Return the current name of each parameter given under an old one."""
    return {
        current_name
        for name in parameter_names
        if (current_name := canonical_parameter_name(country_id, name)) != name
    }


def _share_a_date(
    first: PolicyParameterValueInput, second: PolicyParameterValueInput
) -> bool:
    return (second.end_date is None or first.start_date <= second.end_date) and (
        first.end_date is None or second.start_date <= first.end_date
    )


def _longer_value(
    first: PolicyParameterValueInput, second: PolicyParameterValueInput
) -> PolicyParameterValueInput:
    """Return whichever of two values with one start date ends later."""
    if first.end_date is None or second.end_date is None:
        return first if first.end_date is None else second
    return first if first.end_date >= second.end_date else second


def _merged_parameter_values(
    old_id_values: list[PolicyParameterValueInput],
    current_id_values: list[PolicyParameterValueInput],
) -> list[PolicyParameterValueInput] | None:
    """Merge the values one parameter gets under two IDs; None when they disagree.

    They do when they give a date different values, or when a value with no end
    date shares dates with one from another start date: under one ID, the later
    of the two would end the earlier.
    """
    old_values = [(value, canonical_json(value.value)) for value in old_id_values]
    current_values = [
        (value, canonical_json(value.value)) for value in current_id_values
    ]
    if any(
        _share_a_date(old_value, current_value)
        and (
            old_json != current_json
            or (
                old_value.start_date != current_value.start_date
                and None in (old_value.end_date, current_value.end_date)
            )
        )
        for old_value, old_json in old_values
        for current_value, current_json in current_values
    ):
        return None
    merged = {value.start_date: value for value in current_id_values}
    for value in old_id_values:
        # Two values with one start date share it, so they are equal here.
        same_start = merged.get(value.start_date)
        merged[value.start_date] = (
            value if same_start is None else _longer_value(same_start, value)
        )
    return list(merged.values())


def with_current_parameter_ids(
    content: ResolvedPolicyCreationInput,
    *,
    parameter_names: Mapping[UUID, str],
    current_parameters: Mapping[str, Parameter | DynamicParameter],
) -> ResolvedPolicyCreationInput:
    """Replace the ID of each parameter given under an old name by the current one's.

    ``parameter_names`` holds the names of the content's parameters by ID, and
    ``current_parameters`` the parameters of the same catalog version that
    have the current names of the old ones (``current_names_of_old_parameters``),
    by name. An old parameter keeps its ID when the version has no parameter
    with its current name. A parameter set under both IDs gets the values of
    both, and two equal values with one start date become the one that ends
    later. Raise ParameterNamesConflictError when the two IDs' values can't be
    merged without changing one.
    """
    values_by_parameter: dict[UUID, list[PolicyParameterValueInput]] = {}
    for value in content.parameter_values:
        values_by_parameter.setdefault(value.parameter_id, []).append(value)
    for old_id, old_name in parameter_names.items():
        current_name = canonical_parameter_name(content.country_id, old_name)
        if current_name == old_name or current_name not in current_parameters:
            continue
        current_id = current_parameters[current_name].id
        merged = _merged_parameter_values(
            [
                value.model_copy(update={"parameter_id": current_id})
                for value in values_by_parameter.pop(old_id)
            ],
            values_by_parameter.get(current_id, []),
        )
        if merged is None:
            raise ParameterNamesConflictError(old_name, current_name)
        values_by_parameter[current_id] = merged
    return content.model_copy(
        update={
            "parameter_values": [
                value for values in values_by_parameter.values() for value in values
            ]
        }
    )


def policy_parameter_values_by_policy(
    policy_ids: list[UUID],
    rows: list[tuple[ParameterValue, str]],
) -> dict[UUID, tuple[PolicyParameterValueRead, ...]]:
    """Group named value rows by policy id; every requested policy gets an entry."""
    grouped: dict[UUID, list[PolicyParameterValueRead]] = {
        policy_id: [] for policy_id in policy_ids
    }
    for value, parameter_name in rows:
        if value.policy_id is None:
            continue
        grouped[value.policy_id].append(
            PolicyParameterValueRead(
                id=value.id,
                parameter_id=value.parameter_id,
                parameter_name=parameter_name,
                value=value.value_json,
                start_date=value.start_date,
                end_date=value.end_date,
            )
        )
    return {policy_id: tuple(values) for policy_id, values in grouped.items()}


def policy_missing_parameters(
    policy: PolicyRead,
    *,
    running_model_version_id: UUID,
    running_parameter_names: Container[str],
) -> tuple[str, ...]:
    """Return the parameters a stored policy sets that the running catalog lacks.

    A policy bound to the running catalog version lacks none: its values can
    only name that version's parameters.
    """
    if policy.tax_benefit_model_version_id == running_model_version_id:
        return ()
    return parameters_missing_from_model(
        (value.parameter_name for value in policy.parameter_values),
        running_parameter_names,
    )


def checked_policy_read(
    policy: PolicyRead, missing_parameters: tuple[str, ...] | None
) -> CheckedPolicyRead:
    """Return the policy read with the result of its missing-parameter check."""
    return CheckedPolicyRead(
        **{
            field.name: getattr(policy, field.name)
            for field in dataclass_fields(PolicyRead)
        },
        missing_parameters=missing_parameters,
    )


def policy_read(
    policy: Policy,
    values: dict[UUID, tuple[PolicyParameterValueRead, ...]],
) -> PolicyRead:
    """Convert a stored policy and its grouped values to the service's read model."""
    return PolicyRead(
        id=policy.id,
        country_id=policy.country_id,
        tax_benefit_model_id=policy.tax_benefit_model_id,
        tax_benefit_model_version_id=policy.tax_benefit_model_version_id,
        created_at=policy.created_at,
        updated_at=policy.updated_at,
        parameter_values=values.get(policy.id, ()),
    )


def policy_page(
    rows: list[Policy],
    values: dict[UUID, tuple[PolicyParameterValueRead, ...]],
    *,
    offset: int,
    limit: int,
) -> PolicyPage:
    """Build a page from up to ``limit + 1`` rows.

    The extra row is not returned; it only sets ``has_more``.
    """
    policies = rows[:limit]
    return PolicyPage(
        items=tuple(policy_read(policy, values) for policy in policies),
        offset=offset,
        limit=limit,
        has_more=len(rows) > limit,
    )


def _utc_midnight(value: str) -> datetime:
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        msg = f"legacy period {value!r} is invalid"
        raise LegacyPolicyTranslationError(
            msg, reason=LegacyPolicyTranslationReason.INVALID_PERIOD
        ) from error
    return datetime.combine(parsed, time.min, tzinfo=UTC)


def parse_legacy_period(value: str) -> tuple[datetime, datetime]:
    """Return the UTC-midnight start and end dates of a v1 period key.

    Accept a ``start.end`` ISO date range or a PolicyEngine period such as
    ``2024``. Raise LegacyPolicyTranslationError for anything else.
    """
    invalid_period = LegacyPolicyTranslationReason.INVALID_PERIOD
    if not value or value != value.strip():
        msg = "legacy period must be non-empty"
        raise LegacyPolicyTranslationError(msg, reason=invalid_period)
    if "." in value:
        parts = value.split(".")
        if len(parts) != LEGACY_DATE_RANGE_PART_COUNT:
            msg = f"legacy period {value!r} must contain one date range"
            raise LegacyPolicyTranslationError(msg, reason=invalid_period)
        start_date, end_date = (_utc_midnight(item) for item in parts)
    else:
        try:
            parsed = parse_policyengine_period(value)
            start_date = _utc_midnight(str(parsed.start))
            end_date = _utc_midnight(str(parsed.stop))
        except (TypeError, ValueError) as error:
            msg = f"legacy period {value!r} is invalid"
            raise LegacyPolicyTranslationError(msg, reason=invalid_period) from error
    if end_date < start_date:
        msg = f"legacy period {value!r} ends before it starts"
        raise LegacyPolicyTranslationError(msg, reason=invalid_period)
    return start_date, end_date


def split_legacy_policy(snapshot: LegacyPolicySnapshot) -> LegacyPolicySplit:
    """Split a v1 policy's values into the policy's and its model assumptions.

    The split is ``split_legacy_policy_json``'s, which also gives the UK's
    parameters their current names. Raise LegacyPolicyTranslationError, with
    reason ``conflicting_values``, when a UK policy sets one parameter under
    both its names and they disagree.
    """
    policy_json = snapshot.policy_json
    if not isinstance(policy_json, dict):
        msg = "legacy policy_json must be an object"
        raise TypeError(msg)
    try:
        return split_legacy_policy_json(snapshot.country_id, policy_json)
    except ConflictingParameterSpellingsError as error:
        msg = "legacy parameter names conflict"
        raise LegacyPolicyTranslationError(
            msg, reason=LegacyPolicyTranslationReason.CONFLICTING_VALUES
        ) from error


def _translate_legacy_values(
    country_id: SupportedCountryId,
    values_by_name: Mapping[str, object],
    *,
    selected: SelectedCatalog,
    parameters: Mapping[str, Parameter | DynamicParameter],
) -> ResolvedPolicyCreationInput:
    """Translate one part of a v1 policy's values into content bound to the catalog.

    Every name in ``values_by_name`` is in ``parameters``. Raise
    LegacyPolicyTranslationError for values that are not period objects,
    invalid or conflicting periods, or more values than v2 content may hold.
    """
    parameter_values: list[PolicyParameterValueInput] = []
    for parameter_name in sorted(values_by_name):
        period_values = values_by_name[parameter_name]
        if type(period_values) is not dict:
            msg = (
                f"legacy parameter {parameter_name!r} must contain period/value entries"
            )
            raise LegacyPolicyTranslationError(
                msg, reason=LegacyPolicyTranslationReason.INVALID_PARAMETER_VALUES
            )
        if not period_values:
            msg = f"legacy parameter {parameter_name!r} sets no values"
            raise LegacyPolicyTranslationError(
                msg, reason=LegacyPolicyTranslationReason.EMPTY_PARAMETER_VALUES
            )
        for period_name, value in sorted(period_values.items()):
            if type(period_name) is not str:
                msg = f"legacy parameter {parameter_name!r} has a non-string period"
                raise LegacyPolicyTranslationError(
                    msg, reason=LegacyPolicyTranslationReason.INVALID_PERIOD
                )
            start_date, end_date = parse_legacy_period(period_name)
            parameter_values.append(
                PolicyParameterValueInput(
                    parameter_id=parameters[parameter_name].id,
                    value=value,
                    start_date=start_date,
                    end_date=end_date,
                )
            )
    if len(parameter_values) > MAXIMUM_POLICY_PARAMETER_VALUES:
        msg = "legacy policy has more values than a v2 policy or dynamic may hold"
        raise LegacyPolicyTranslationError(
            msg, reason=LegacyPolicyTranslationReason.TOO_MANY_VALUES
        )
    try:
        content = PolicyCreationInput(
            country_id=country_id,
            tax_benefit_model_id=selected.model.id,
            parameter_values=parameter_values,
        )
    except ValueError as error:
        # The count is checked above, so what remains is two values for one
        # parameter with the same start date.
        msg = "legacy parameter periods or values conflict"
        raise LegacyPolicyTranslationError(
            msg, reason=LegacyPolicyTranslationReason.CONFLICTING_VALUES
        ) from error
    return validate_policy_catalog(
        content,
        selected=selected,
        resolved_parameter_ids={parameters[name].id for name in values_by_name},
    )


def translate_legacy_policy(
    snapshot: LegacyPolicySnapshot,
    *,
    selected: SelectedCatalog,
    parameters: Mapping[str, Parameter | DynamicParameter],
) -> LegacyPolicyTranslation:
    """Translate a v1 policy into a policy and a dynamic bound to the running catalog.

    The v1 policy's model assumptions (``policyengine_api.dynamic_parameters``)
    become the dynamic's content, None when it sets none, and the rest the
    policy's, which may be empty. The UK's old parameter names are replaced
    first (``split_legacy_policy``).

    The country package version the v1 policy was saved under is not compared:
    API v1 simulates an old policy with the running package, so the copy
    binds it to the running catalog the same way.

    ``parameters`` holds the running catalog's parameters with the split's
    parameter names, keyed by name: its policy parameters for the policy's
    values and its dynamic parameters for the model assumptions. Raise
    LegacyPolicyTranslationError, with a fixed reason, if the v1 policy sets a
    parameter the catalog lacks, sets no value for a parameter, or has invalid
    or conflicting periods or names.
    """
    split = split_legacy_policy(snapshot)
    if parameters_missing_from_model(
        [*split.policy_values, *split.dynamic_values], parameters
    ):
        msg = "every legacy parameter path must exist in the running catalog"
        raise LegacyPolicyTranslationError(
            msg, reason=LegacyPolicyTranslationReason.MISSING_PARAMETERS
        )
    policy = _translate_legacy_values(
        snapshot.country_id,
        split.policy_values,
        selected=selected,
        parameters=parameters,
    )
    dynamic = (
        _translate_legacy_values(
            snapshot.country_id,
            split.dynamic_values,
            selected=selected,
            parameters=parameters,
        )
        if split.dynamic_values
        else None
    )
    return LegacyPolicyTranslation(policy=policy, dynamic=dynamic)
