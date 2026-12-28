"""Database-independent validation for v2 policy operations."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Container, Iterable
    from uuid import UUID

    from policyengine_api.data.v2.catalog.catalog_selection_validation import (
        SelectedCatalog,
    )
    from policyengine_api.data.v2.models import LegacyPolicyMapping
    from policyengine_api.services.v2.policies.types import (
        LegacyPolicyTranslationReason,
        PolicyCreationInput,
        ResolvedPolicyCreationInput,
    )


# The most dated values a policy or dynamic may hold. The largest US or UK v1
# policy, 99494, holds 2,638 (issue #4364). A request of 5,000 numeric values,
# each with both dates, takes about 755 KB, under the policy and dynamic
# routes' 1 MiB request limit, so a policy of that many numeric values that
# translation accepts can also be created through the routes. Longer values,
# such as strings or lists, can reach the request limit first.
MAXIMUM_POLICY_PARAMETER_VALUES = 5_000
MAXIMUM_JSON_NESTING = 100


class PolicyCatalogValidationError(ValueError):
    """Raised when policy content does not belong to the selected catalog."""


class ParameterNamesConflictError(PolicyCatalogValidationError):
    """Raised when content sets one parameter's two IDs to different values.

    A country package that renames a parameter can keep the old name beside
    the current one, so its catalog has an ID for each
    (``policyengine_api.dynamic_parameters``). ``parameter_names`` holds the
    old name, then the current one.
    """

    def __init__(self, old_name: str, current_name: str) -> None:
        """Name the parameter's two names."""
        self.parameter_names = (old_name, current_name)
        super().__init__(old_name, current_name)

    def __str__(self) -> str:
        """Name both paths."""
        old_name, current_name = self.parameter_names
        return (
            "parameter_values set one parameter under its old and its current "
            f"name, with values that conflict: {old_name}, {current_name}"
        )


class PolicyNotFoundError(LookupError):
    """Raised when a policy UUID is absent from the selected country."""


class PolicyCreationIntegrityError(RuntimeError):
    """Raised when stored policy content cannot support safe deduplication."""


class PolicyContentHashCollisionError(PolicyCreationIntegrityError):
    """Raised when equal version/hash keys identify different canonical bytes."""


class LegacyPolicyMappingIntegrityError(RuntimeError):
    """Raised when one immutable v1 identity maps inconsistently."""


class LegacyPolicyTranslationError(ValueError):
    """Raised when committed v1 content cannot be interpreted exactly.

    ``reason`` is a fixed code that copy failure logs record; the message is
    never logged.
    """

    def __init__(self, message: str, *, reason: LegacyPolicyTranslationReason) -> None:
        """Keep the message for debugging and the fixed reason for logs."""
        super().__init__(message)
        self.reason = reason


class PolicySetsDynamicParametersError(ValueError):
    """Raised when a policy sets parameters only a dynamic may hold.

    These are the model's assumptions, every parameter under
    ``gov.simulation.`` plus the US's ``simulation.`` and the UK's
    ``gov.dynamic.`` (``policyengine_api.dynamic_parameters``), sent as a
    dynamic through
    ``POST /v2/dynamics``. ``parameter_names`` lists them, sorted.
    """

    def __init__(self, parameter_names: tuple[str, ...]) -> None:
        """Name each parameter the policy may not set."""
        self.parameter_names = parameter_names
        super().__init__(parameter_names)

    def __str__(self) -> str:
        """Say which parameters to send as a dynamic, and where."""
        return (
            "A policy cannot set the model's assumptions, the parameters under "
            "gov.simulation (plus simulation in the US and gov.dynamic in the "
            "UK): send them as a dynamic through POST /v2/dynamics. This policy "
            "sets: " + ", ".join(self.parameter_names)
        )


def refuse_dynamic_parameters(dynamic_parameter_names: Iterable[str]) -> None:
    """Raise PolicySetsDynamicParametersError when the policy sets model assumptions.

    ``dynamic_parameter_names`` names the requested parameters found among the
    catalog version's dynamic parameters rather than its policy parameters.
    """
    names = tuple(sorted(set(dynamic_parameter_names)))
    if names:
        raise PolicySetsDynamicParametersError(names)


class PolicyParametersMissingError(ValueError):
    """Raised when a policy sets parameters the running catalog version lacks.

    A calculation refuses such a policy before anything runs, rather than
    calculate it without those values; ``missing_parameters`` lists them,
    sorted.
    """

    def __init__(self, policy_id: UUID, missing_parameters: tuple[str, ...]) -> None:
        """Name the policy and the parameters it sets that are missing."""
        self.policy_id = policy_id
        self.missing_parameters = missing_parameters
        # The arguments, in order, so copy and pickle can rebuild the error.
        super().__init__(policy_id, missing_parameters)

    def __str__(self) -> str:
        """Name the policy and each missing parameter."""
        return (
            f"Policy {self.policy_id} sets parameters the running catalog "
            f"version does not have: {', '.join(self.missing_parameters)}"
        )


def require_policy_parameters_present(
    policy_id: UUID, missing_parameters: tuple[str, ...] | None
) -> None:
    """Raise PolicyParametersMissingError when the policy sets missing parameters.

    ``missing_parameters`` is a checked policy's (``CheckedPolicyRead``): None
    when the running PolicyEngine.py version has no published catalog for the
    country, so nothing could be checked, which passes.
    """
    if missing_parameters:
        raise PolicyParametersMissingError(policy_id, missing_parameters)


def parameters_missing_from_model(
    policy_parameter_names: Iterable[str],
    model_parameter_names: Container[str],
) -> tuple[str, ...]:
    """Return the parameter paths a policy sets that the model does not have.

    Each absent path appears once, in sorted order; an empty tuple means every
    path exists. The v2 copy of a v1 policy is refused when it is not empty, and
    the policy routes report it as a policy's ``missing_parameters``.
    """
    return tuple(
        sorted(
            {
                name
                for name in policy_parameter_names
                if name not in model_parameter_names
            }
        )
    )


def require_json_value(
    value: Any,  # noqa: ANN401  # exact type() dispatch that mypy cannot narrow
    *,
    depth: int = 0,
    containers: frozenset[int] = frozenset(),
) -> object:
    """Reject values that cannot be represented as standards-compliant JSON."""
    if depth > MAXIMUM_JSON_NESTING:
        msg = "JSON values must not exceed 100 nested containers"
        raise ValueError(msg)
    if value is None or type(value) in {str, bool, int}:
        return value
    if type(value) is float:
        if not math.isfinite(value):
            msg = "JSON numbers must be finite"
            raise ValueError(msg)
        return value
    if type(value) not in {list, dict}:
        msg = "value must contain only standards-compliant JSON types"
        raise ValueError(msg)
    _require_json_container(value, depth=depth, containers=containers)
    return value


def _require_json_container(
    container: list[Any] | dict[Any, Any],
    *,
    depth: int,
    containers: frozenset[int],
) -> None:
    """Check a JSON list's items or object's members, rejecting reference cycles.

    ``containers`` holds the identities of the containers enclosing this one.
    """
    identity = id(container)
    if identity in containers:
        msg = "JSON values must not contain reference cycles"
        raise ValueError(msg)
    nested_containers = containers | {identity}
    # The caller admits only exact lists and dicts, so isinstance is exact here.
    if isinstance(container, list):
        for item in container:
            require_json_value(item, depth=depth + 1, containers=nested_containers)
        return
    for key, item in container.items():
        if type(key) is not str:
            msg = "JSON object keys must be strings"
            raise ValueError(msg)
        require_json_value(item, depth=depth + 1, containers=nested_containers)


def normalize_utc(value: datetime) -> datetime:
    """Require a time-zone-aware value and normalize it to UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        msg = "effective dates must include a UTC offset"
        raise ValueError(msg)
    return value.astimezone(UTC)


def validate_policy_catalog(
    policy_input: PolicyCreationInput,
    *,
    selected: SelectedCatalog,
    resolved_parameter_ids: set[UUID],
) -> ResolvedPolicyCreationInput:
    """Validate preloaded catalog records and bind them to policy content."""
    from policyengine_api.services.v2.policies.types import (  # noqa: PLC0415  # types imports this module
        ResolvedPolicyCreationInput,
    )

    if policy_input.tax_benefit_model_id != selected.model.id:
        msg = "tax_benefit_model_id does not match the selected country catalog"
        raise PolicyCatalogValidationError(msg)
    requested_parameter_ids = {
        value.parameter_id for value in policy_input.parameter_values
    }
    if resolved_parameter_ids != requested_parameter_ids:
        msg = "every parameter_id must belong to the selected model version"
        raise PolicyCatalogValidationError(msg)
    return ResolvedPolicyCreationInput(
        country_id=policy_input.country_id,
        tax_benefit_model_id=selected.model.id,
        tax_benefit_model_version_id=selected.model_version.id,
        policyengine_version=selected.policyengine_version,
        parameter_values=policy_input.parameter_values,
    )


def verify_legacy_policy_mapping(
    mapping: LegacyPolicyMapping,
    *,
    source_policy_hash: str,
) -> None:
    """Require an existing mapping to come from the same v1 content, without SQL.

    A v1 policy's content changes only when scripts/rewrite_stored_policies.py
    replaces its old parameter names, which gives the mapping the new hash too.
    So a mapping with the same source hash is the copy, whichever catalog
    version translated it.
    """
    if mapping.source_policy_hash != source_policy_hash:
        msg = "legacy policy identity was presented with a different source hash"
        raise LegacyPolicyMappingIntegrityError(msg)
