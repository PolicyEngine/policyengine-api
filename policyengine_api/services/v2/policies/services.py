"""Router-facing and legacy-mirroring services for v2 policies."""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.constants import POLICYENGINE_VERSION
from policyengine_api.data.v2.catalog.catalog_selection_validation import (
    MetadataCatalogNotPublishedError,
)
from policyengine_api.services.v2.dynamics.database_connectors.reads import (
    read_dynamic_parameters_by_name,
    read_version_dynamic_parameter_names,
)
from policyengine_api.services.v2.dynamics.transformations import (
    dynamic_creation_input,
)
from policyengine_api.services.v2.policies.database_connectors.creates import (
    create_legacy_policy_mapping,
    create_parameter_values,
    create_policy,
)
from policyengine_api.services.v2.policies.database_connectors.reads import (
    read_legacy_policy_mapping,
    read_model_version,
    read_parameter_values,
    read_parameter_values_with_names,
    read_parameters_by_name,
    read_policy_by_content_identity,
    read_policy_catalog,
    read_policy_row,
    read_policy_rows,
    read_version_parameter_names,
)
from policyengine_api.services.v2.policies.transformations import (
    canonical_policy_document,
    canonicalize_policy,
    checked_policy_read,
    current_names_of_old_parameters,
    policy_missing_parameters,
    policy_page,
    policy_parameter_values_by_policy,
    policy_read,
    split_legacy_policy,
    stored_policy_creation_input,
    translate_legacy_policy,
    with_current_parameter_ids,
)
from policyengine_api.services.v2.policies.types import (
    CanonicalPolicyContent,
    CheckedPolicyPage,
    CheckedPolicyRead,
    LegacyPolicyCopy,
    LegacyPolicyMappingInput,
    LegacyPolicyPersistenceResult,
    LegacyPolicySnapshot,
    NativePolicyCreation,
    NativePolicyCreationInput,
    PolicyCreationInput,
    PolicyCreationResult,
    PolicyPage,
    PolicyRead,
    ResolvedPolicyCreationInput,
)
from policyengine_api.services.v2.policies.validators import (
    LegacyPolicyMappingIntegrityError,
    PolicyContentHashCollisionError,
    PolicyCreationIntegrityError,
    PolicyNotFoundError,
    parameters_missing_from_model,
    refuse_dynamic_parameters,
    validate_policy_catalog,
    verify_legacy_policy_mapping,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.data.v2.models import DynamicParameter, Parameter
    from policyengine_api.services.v2.policies.database_session import (
        PolicyDatabaseSession,
    )
    from policyengine_api.services.v2.policies.types import LegacyPolicyTranslation


def resolve_policy_creation_input(
    session: Session,
    policy_input: PolicyCreationInput,
    *,
    policyengine_version: str | None = None,
    running_policyengine_version: str = POLICYENGINE_VERSION,
) -> ResolvedPolicyCreationInput:
    """Bind policy content to the selected catalog's model version.

    Its parameter IDs name the version's policy parameters, and the ID of a
    parameter's old name is replaced by the ID of its current name in the
    same version. Raise PolicyCatalogValidationError if the model or any
    parameter id is in neither of the version's parameter tables,
    PolicySetsDynamicParametersError, naming them, if any is one of its
    dynamic parameters, which only a dynamic may hold, and
    ParameterNamesConflictError if the content sets one parameter under both
    names with different values.
    """
    selected = read_policy_catalog(
        session,
        policy_input.country_id,
        policyengine_version=policyengine_version,
        running_policyengine_version=running_policyengine_version,
    )
    requested_parameter_ids = {
        value.parameter_id for value in policy_input.parameter_values
    }
    parameter_names = read_version_parameter_names(
        session,
        model_version_id=selected.model_version.id,
        requested_ids=requested_parameter_ids,
    )
    dynamic_parameter_names = read_version_dynamic_parameter_names(
        session,
        model_version_id=selected.model_version.id,
        requested_ids=requested_parameter_ids - set(parameter_names),
    )
    resolved = validate_policy_catalog(
        policy_input,
        selected=selected,
        resolved_parameter_ids={*parameter_names, *dynamic_parameter_names},
    )
    refuse_dynamic_parameters(dynamic_parameter_names.values())
    return with_current_parameter_ids(
        resolved,
        parameter_names=parameter_names,
        current_parameters=read_parameters_by_name(
            session,
            model_version_id=selected.model_version.id,
            names=current_names_of_old_parameters(
                policy_input.country_id, parameter_names.values()
            ),
        ),
    )


def create_resolved_policy(
    session: Session,
    policy_input: ResolvedPolicyCreationInput,
    *,
    canonicalizer: Callable[
        [ResolvedPolicyCreationInput], CanonicalPolicyContent
    ] = canonicalize_policy,
) -> PolicyCreationResult:
    """Store a resolved policy, or return the existing one with identical content.

    Raise PolicyCreationIntegrityError if the hash conflict finds no usable row,
    and PolicyContentHashCollisionError if the stored row's canonical bytes differ.
    """
    content = canonicalizer(policy_input)
    created_policy_id = create_policy(
        session,
        policy_input,
        canonicalization_version=content.version,
        content_hash=content.content_hash,
    )
    if created_policy_id is not None:
        create_parameter_values(
            session,
            policy_id=created_policy_id,
            policy_input=policy_input,
        )
        return PolicyCreationResult(policy_id=created_policy_id, created=True)

    existing = read_policy_by_content_identity(
        session,
        canonicalization_version=content.version,
        content_hash=content.content_hash,
    )
    if existing is None:
        msg = "policy hash conflict did not resolve to a stored policy"
        raise PolicyCreationIntegrityError(msg)
    model_version = read_model_version(session, existing.tax_benefit_model_version_id)
    if model_version is None:
        msg = "stored policy references an absent model version"
        raise PolicyCreationIntegrityError(msg)
    stored_input = stored_policy_creation_input(
        existing,
        model_version,
        read_parameter_values(session, existing.id),
    )
    if canonical_policy_document(stored_input) != content.document:
        msg = "stored policy content differs for the same canonical version and hash"
        raise PolicyContentHashCollisionError(msg)
    return PolicyCreationResult(policy_id=existing.id, created=False)


def read_complete_policy(
    session: Session, *, country_id: str, policy_id: UUID
) -> PolicyRead:
    """Return one policy of this country, or raise PolicyNotFoundError."""
    policy = read_policy_row(session, country_id=country_id, policy_id=policy_id)
    if policy is None:
        msg = f"policy {policy_id} was not found"
        raise PolicyNotFoundError(msg)
    values = policy_parameter_values_by_policy(
        [policy.id], read_parameter_values_with_names(session, [policy.id])
    )
    return policy_read(policy, values)


def read_policy_page(
    session: Session,
    *,
    country_id: str,
    tax_benefit_model_id: UUID | None,
    offset: int,
    limit: int,
) -> PolicyPage:
    """Return a page of policies with their values, optionally for one model."""
    rows = read_policy_rows(
        session,
        country_id=country_id,
        tax_benefit_model_id=tax_benefit_model_id,
        offset=offset,
        limit=limit,
    )
    displayed_rows = rows[:limit]
    policy_ids = [policy.id for policy in displayed_rows]
    values = policy_parameter_values_by_policy(
        policy_ids, read_parameter_values_with_names(session, policy_ids)
    )
    return policy_page(rows, values, offset=offset, limit=limit)


def _running_model_version_id(
    session: Session, *, country_id: str, running_policyengine_version: str
) -> UUID | None:
    """Return the running catalog's model version, which parameters are checked against.

    Return None when the running PolicyEngine.py version has no published
    catalog for the country, since nothing can be checked. A catalog that
    cannot be queried raises, as any other read would.
    """
    try:
        selected = read_policy_catalog(
            session,
            country_id,
            running_policyengine_version=running_policyengine_version,
        )
    except MetadataCatalogNotPublishedError:
        return None
    return selected.model_version.id


def with_missing_parameters(
    session: Session,
    policies: tuple[PolicyRead, ...],
    *,
    country_id: str,
    running_policyengine_version: str = POLICYENGINE_VERSION,
) -> tuple[CheckedPolicyRead, ...]:
    """Return the policies with the parameters each sets that the running catalog lacks.

    Each policy's ``missing_parameters`` is None when the running PolicyEngine.py
    version has no published catalog for the country, since nothing can be
    checked. A catalog that cannot be queried raises, as any other read would.
    """
    running_model_version_id = _running_model_version_id(
        session,
        country_id=country_id,
        running_policyengine_version=running_policyengine_version,
    )
    if running_model_version_id is None:
        return tuple(checked_policy_read(policy, None) for policy in policies)
    names_to_check = {
        value.parameter_name
        for policy in policies
        if policy.tax_benefit_model_version_id != running_model_version_id
        for value in policy.parameter_values
    }
    running_parameters = read_parameters_by_name(
        session, model_version_id=running_model_version_id, names=names_to_check
    )
    return tuple(
        checked_policy_read(
            policy,
            policy_missing_parameters(
                policy,
                running_model_version_id=running_model_version_id,
                running_parameter_names=running_parameters,
            ),
        )
        for policy in policies
    )


def parameters_missing_from_running_catalog(
    session: Session,
    *,
    country_id: str,
    parameter_names: Collection[str],
    running_policyengine_version: str = POLICYENGINE_VERSION,
) -> tuple[str, ...] | None:
    """Return the named parameters the running catalog version lacks, sorted.

    A name is present when the version has it as a policy parameter or as a
    dynamic parameter (one of the model's assumptions, which ``/calculate``
    accepts in a policy). Return None when the running PolicyEngine.py
    version has no published catalog for the country, since nothing can be
    checked. A catalog that cannot be queried raises, as any other read
    would.
    """
    model_version_id = _running_model_version_id(
        session,
        country_id=country_id,
        running_policyengine_version=running_policyengine_version,
    )
    if model_version_id is None:
        return None
    requested_names = set(parameter_names)
    policy_parameters = read_parameters_by_name(
        session, model_version_id=model_version_id, names=requested_names
    )
    dynamic_parameters = read_dynamic_parameters_by_name(
        session,
        model_version_id=model_version_id,
        names=requested_names - set(policy_parameters),
    )
    return parameters_missing_from_model(
        requested_names, {*policy_parameters, *dynamic_parameters}
    )


def translated_legacy_policy(
    session: Session,
    snapshot: LegacyPolicySnapshot,
    *,
    running_policyengine_version: str = POLICYENGINE_VERSION,
) -> LegacyPolicyTranslation:
    """Translate a v1 policy against the running catalog, writing nothing.

    Raise LegacyPolicyTranslationError, with a fixed reason, when the running
    catalog can't hold it.
    """
    selected = read_policy_catalog(
        session,
        snapshot.country_id,
        running_policyengine_version=running_policyengine_version,
    )
    split = split_legacy_policy(snapshot)
    # Each part's names are looked up in its own table (C1 · 50): the policy's
    # among policy parameters, the model assumptions among dynamic parameters.
    parameters: dict[str, Parameter | DynamicParameter] = {
        **read_parameters_by_name(
            session,
            model_version_id=selected.model_version.id,
            names=set(split.policy_values),
        ),
        **read_dynamic_parameters_by_name(
            session,
            model_version_id=selected.model_version.id,
            names=set(split.dynamic_values),
        ),
    }
    return translate_legacy_policy(snapshot, selected=selected, parameters=parameters)


def store_translated_legacy_policy(
    session: Session, translation: LegacyPolicyTranslation
) -> LegacyPolicyCopy:
    """Store a translated v1 policy's policy and dynamic, or find them stored.

    It maps no v1 ID to them.
    """
    from policyengine_api.services.v2.dynamics.services import (
        create_resolved_dynamic,
    )

    policy_result = create_resolved_policy(session, translation.policy)
    dynamic_result = (
        None
        if translation.dynamic is None
        else create_resolved_dynamic(
            session, dynamic_creation_input(translation.dynamic)
        )
    )
    return LegacyPolicyCopy(
        policy_id=policy_result.policy_id,
        policy_created=policy_result.created,
        dynamic_id=None if dynamic_result is None else dynamic_result.dynamic_id,
        dynamic_created=dynamic_result is not None and dynamic_result.created,
    )


def mirror_legacy_policy_in_session(
    session: Session,
    snapshot: LegacyPolicySnapshot,
    *,
    running_policyengine_version: str = POLICYENGINE_VERSION,
) -> LegacyPolicyPersistenceResult:
    """Copy one committed v1 policy into v2 and map its v1 id to the result.

    The policy is translated against the running catalog, whichever country
    package version it was saved under. Its model assumptions (every
    ``gov.simulation.`` value, the US's ``simulation.`` and the UK's
    ``gov.dynamic.``) are copied into
    a dynamic, and the rest into the policy, which is empty when nothing else
    remains, each under its current name (``canonical_parameter_name``); the
    mapping names both. A v1 policy that sets no assumptions maps to no
    dynamic. A v1 policy that already has a v2 copy returns that copy without
    being translated again, so writing it again after a PolicyEngine.py or
    country package upgrade still succeeds. A copy made before the split
    existed maps to no dynamic; operator step C1 · 49 moved its assumptions
    into a dynamic before revision 7f7335f0eb31, after which no policy can
    hold one. Raise
    LegacyPolicyMappingIntegrityError if the v1 id is already mapped with a
    different source hash.
    """
    existing = read_legacy_policy_mapping(
        session,
        country_id=snapshot.country_id,
        legacy_policy_id=snapshot.legacy_policy_id,
        lock=True,
    )
    if existing is not None:
        # The same source hash means the mapped v2 policy is still the copy,
        # whichever catalog is running now (verify_legacy_policy_mapping).
        verify_legacy_policy_mapping(
            existing, source_policy_hash=snapshot.source_policy_hash
        )
        return LegacyPolicyPersistenceResult(
            policy_id=existing.policy_id,
            policy_created=False,
            mapping_created=False,
            dynamic_id=existing.dynamic_id,
        )

    copied = store_translated_legacy_policy(
        session,
        translated_legacy_policy(
            session,
            snapshot,
            running_policyengine_version=running_policyengine_version,
        ),
    )
    mapping_id = create_legacy_policy_mapping(
        session,
        LegacyPolicyMappingInput(
            country_id=snapshot.country_id,
            legacy_policy_id=snapshot.legacy_policy_id,
            source_policy_hash=snapshot.source_policy_hash,
            policy_id=copied.policy_id,
            dynamic_id=copied.dynamic_id,
        ),
    )
    if mapping_id is not None:
        return LegacyPolicyPersistenceResult(
            policy_id=copied.policy_id,
            policy_created=copied.policy_created,
            mapping_created=True,
            dynamic_id=copied.dynamic_id,
            dynamic_created=copied.dynamic_created,
        )
    concurrent = read_legacy_policy_mapping(
        session,
        country_id=snapshot.country_id,
        legacy_policy_id=snapshot.legacy_policy_id,
        lock=False,
    )
    if concurrent is None:
        msg = "legacy policy mapping conflict did not resolve to a stored row"
        raise LegacyPolicyMappingIntegrityError(msg)
    # A concurrent copy mapped the policy first. As with a mapping found at the
    # start, the same source hash makes its v2 policy the copy, even when it was
    # translated with another catalog version than this one. If this copy's
    # translation differed, the v2 policy and dynamic it inserted commit
    # without a mapping, and the result's policy_created and dynamic_created
    # are false because it reports the mapped ones, not those.
    verify_legacy_policy_mapping(
        concurrent, source_policy_hash=snapshot.source_policy_hash
    )
    return LegacyPolicyPersistenceResult(
        policy_id=concurrent.policy_id,
        policy_created=False,
        mapping_created=False,
        dynamic_id=concurrent.dynamic_id,
    )


class V2PolicyService:
    """Sequence policy operations while delegating database lifetime management."""

    def __init__(
        self,
        database_session: PolicyDatabaseSession,
        *,
        running_policyengine_version: str = POLICYENGINE_VERSION,
    ) -> None:
        """Open sessions through ``database_session``.

        ``running_policyengine_version`` selects the catalog when a request names none.
        """
        self._database_session = database_session
        self._running_policyengine_version = running_policyengine_version

    def create_policy(
        self, policy_input: NativePolicyCreationInput
    ) -> NativePolicyCreation:
        """Store native policy content, deduplicated by content hash.

        Return the stored policy and whether this call created it.
        """
        content = PolicyCreationInput.model_validate(
            policy_input.model_dump(exclude={"policyengine_version"})
        )
        with self._database_session.transaction() as session:
            resolved = resolve_policy_creation_input(
                session,
                content,
                policyengine_version=policy_input.policyengine_version,
                running_policyengine_version=self._running_policyengine_version,
            )
            persisted = create_resolved_policy(session, resolved)
            item = read_complete_policy(
                session,
                country_id=policy_input.country_id,
                policy_id=persisted.policy_id,
            )
            (checked,) = with_missing_parameters(
                session,
                (item,),
                country_id=policy_input.country_id,
                running_policyengine_version=self._running_policyengine_version,
            )
        return NativePolicyCreation(item=checked, created=persisted.created)

    def get_policy(self, *, country_id: str, policy_id: UUID) -> CheckedPolicyRead:
        """Return one policy of this country, or raise PolicyNotFoundError.

        Its ``missing_parameters`` are checked against the running catalog.
        """
        with self._database_session.read() as session:
            item = read_complete_policy(
                session, country_id=country_id, policy_id=policy_id
            )
            (checked,) = with_missing_parameters(
                session,
                (item,),
                country_id=country_id,
                running_policyengine_version=self._running_policyengine_version,
            )
        return checked

    def parameters_missing_from_running_catalog(
        self, *, country_id: str, parameter_names: Collection[str]
    ) -> tuple[str, ...] | None:
        """Return the named parameters the running catalog version lacks, sorted.

        As ``parameters_missing_from_running_catalog``: a name is present as a
        policy or a dynamic parameter, and None means the running version has
        no published catalog for the country.
        """
        if not parameter_names:
            return ()
        with self._database_session.read() as session:
            return parameters_missing_from_running_catalog(
                session,
                country_id=country_id,
                parameter_names=parameter_names,
                running_policyengine_version=self._running_policyengine_version,
            )

    def list_policies(
        self,
        *,
        country_id: str,
        tax_benefit_model_id: UUID | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> CheckedPolicyPage:
        """Return a page of policies, optionally for one tax-benefit model.

        Each policy's ``missing_parameters`` are checked against the running
        catalog.
        """
        with self._database_session.read() as session:
            page = read_policy_page(
                session,
                country_id=country_id,
                tax_benefit_model_id=tax_benefit_model_id,
                offset=offset,
                limit=limit,
            )
            items = with_missing_parameters(
                session,
                page.items,
                country_id=country_id,
                running_policyengine_version=self._running_policyengine_version,
            )
        return CheckedPolicyPage(
            items=items, offset=page.offset, limit=page.limit, has_more=page.has_more
        )

    def mirror_legacy_policy(
        self, snapshot: LegacyPolicySnapshot
    ) -> LegacyPolicyPersistenceResult:
        """Copy one committed v1 policy into v2 in its own transaction."""
        with self._database_session.transaction() as session:
            return mirror_legacy_policy_in_session(
                session,
                snapshot,
                running_policyengine_version=self._running_policyengine_version,
            )
