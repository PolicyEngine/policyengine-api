"""The policy and household copies the one-time saved-record migration makes.

An API v1 policy is planned before anything is written: its parameters are
looked up in the running catalog, its policy's among policy parameters and
its model assumptions among dynamic parameters, and the parameters the
catalog lacks are listed. A whole API v1 policy is then copied into API v2 by
API v1's policy copy (``mirror_legacy_policy_in_session``), which splits its
model assumptions into a dynamic and maps the API v1 ID to the pair. What the
second mode keeps of a policy with missing parameters is stored on its own,
without an API v1 ID mapping, since it isn't a copy of the API v1 policy
(A1 · 6). An API v1 household is copied by
``mirror_legacy_household_in_session``. Each step works in the caller's
session, and a step that can't copy raises SavedRecordMigrationRefusal with
its reason.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import ValidationError

from policyengine_api.data.v2.catalog.catalog_selection_validation import (
    MetadataCatalogNotPublishedError,
)
from policyengine_api.services.v2.dynamics.database_connectors.reads import (
    read_dynamic_parameters_by_name,
)
from policyengine_api.services.v2.dynamics.transformations import (
    dynamic_creation_input,
)
from policyengine_api.services.v2.dynamics.validators import (
    DynamicCreationIntegrityError,
)
from policyengine_api.services.v2.households.database_connectors.reads import (
    read_legacy_household_mapping,
)
from policyengine_api.services.v2.households.transformations import (
    LEGACY_HOUSEHOLD_FINGERPRINT_VERSION,
    legacy_household_fingerprint,
    translate_legacy_household,
)
from policyengine_api.services.v2.households.validators import (
    HouseholdCreationIntegrityError,
    HouseholdValidationError,
    LegacyHouseholdMappingIntegrityError,
    LegacyHouseholdTranslationError,
    verify_legacy_household_mapping,
)
from policyengine_api.services.v2.policies.database_connectors.reads import (
    read_legacy_policy_mapping,
    read_parameters_by_name,
    read_policy_catalog,
)
from policyengine_api.services.v2.policies.transformations import (
    split_legacy_policy,
    translate_legacy_policy,
)
from policyengine_api.services.v2.policies.validators import (
    LegacyPolicyMappingIntegrityError,
    LegacyPolicyTranslationError,
    PolicyCatalogValidationError,
    PolicyCreationIntegrityError,
    verify_legacy_policy_mapping,
)
from policyengine_api.services.v2.saved_record_migration.database_connectors.reads import (  # noqa: E501  # a dotted module path cannot be wrapped
    read_household_default_year,
)
from policyengine_api.services.v2.saved_record_migration.transformations import (
    kept_policy_snapshot,
)
from policyengine_api.services.v2.saved_record_migration.types import (
    FailureReason,
    PolicyMigrationPlan,
    PolicySide,
    StoredPolicy,
)
from policyengine_api.services.v2.saved_record_migration.validators import (
    SavedRecordMigrationRefusal,
)

if TYPE_CHECKING:
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.data.v2.models import DynamicParameter, Parameter
    from policyengine_api.services.v2.households.types import (
        LegacyHouseholdSnapshot,
    )
    from policyengine_api.services.v2.policies.types import LegacyPolicySnapshot

POLICY_COPY_ERRORS = (
    LegacyPolicyTranslationError,
    LegacyPolicyMappingIntegrityError,
    PolicyCatalogValidationError,
    PolicyCreationIntegrityError,
    DynamicCreationIntegrityError,
    ValidationError,
)
HOUSEHOLD_COPY_ERRORS = (
    LegacyHouseholdTranslationError,
    LegacyHouseholdMappingIntegrityError,
    HouseholdValidationError,
    HouseholdCreationIntegrityError,
    ValidationError,
)


def _not_copyable(
    snapshot: LegacyPolicySnapshot, error: Exception
) -> SavedRecordMigrationRefusal:
    return SavedRecordMigrationRefusal(
        FailureReason.POLICY_NOT_COPYABLE,
        f"API v1 policy {snapshot.legacy_policy_id} can't be copied: {error}",
    )


def plan_policy_in_session(
    session: Session,
    snapshot: LegacyPolicySnapshot,
    *,
    drop_missing_parameters: bool,
    running_policyengine_version: str,
) -> PolicyMigrationPlan:
    """Work out how the API v1 policy migrates, writing nothing.

    A whole API v1 policy without a copy is translated, so an error the copy
    would raise is found before anything is written. In the second mode,
    what is kept of a policy with missing parameters is translated too.

    Missing parameters are found before an existing copy is looked up, on
    purpose: a copy bound to an older catalog sets the parameters the running
    catalog lacks too, which API v1's ``missing_parameters`` check reports
    for it. So A1 · 6 leaves such a policy's rows, as it leaves a policy
    without a copy, and the second mode gives them a policy of what still
    exists, which saved reforms the copy already served don't share.
    """
    try:
        selected = read_policy_catalog(
            session,
            snapshot.country_id,
            running_policyengine_version=running_policyengine_version,
        )
    except MetadataCatalogNotPublishedError as error:
        msg = f"the running catalog of {snapshot.country_id} isn't published"
        raise SavedRecordMigrationRefusal(
            FailureReason.CATALOG_NOT_PUBLISHED, msg
        ) from error
    try:
        split = split_legacy_policy(snapshot)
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
        missing = tuple(
            sorted({*split.policy_values, *split.dynamic_values} - set(parameters))
        )
        if missing and not drop_missing_parameters:
            return PolicyMigrationPlan(
                snapshot=snapshot,
                missing_parameters=missing,
                sets_policy_values=bool(split.policy_values),
                sets_dynamic_values=bool(split.dynamic_values),
            )
        if not missing:
            mapping = read_legacy_policy_mapping(
                session,
                country_id=snapshot.country_id,
                legacy_policy_id=snapshot.legacy_policy_id,
                lock=False,
            )
            if mapping is None:
                translate_legacy_policy(
                    snapshot, selected=selected, parameters=parameters
                )
            else:
                # A mapping from another source fails the copy, so the plan too.
                verify_legacy_policy_mapping(
                    mapping, source_policy_hash=snapshot.source_policy_hash
                )
            return PolicyMigrationPlan(
                snapshot=snapshot,
                missing_parameters=(),
                sets_policy_values=bool(split.policy_values),
                sets_dynamic_values=bool(split.dynamic_values),
                existing_policy_id=None if mapping is None else mapping.policy_id,
                existing_dynamic_id=None if mapping is None else mapping.dynamic_id,
            )
        kept = kept_policy_snapshot(snapshot, split, missing=missing)
        kept_split = split_legacy_policy(kept)
        if not kept_split.policy_values and not kept_split.dynamic_values:
            return PolicyMigrationPlan(
                snapshot=snapshot,
                missing_parameters=missing,
                sets_policy_values=False,
                sets_dynamic_values=False,
            )
        return PolicyMigrationPlan(
            snapshot=snapshot,
            missing_parameters=missing,
            sets_policy_values=bool(kept_split.policy_values),
            sets_dynamic_values=bool(kept_split.dynamic_values),
            kept_translation=translate_legacy_policy(
                kept, selected=selected, parameters=parameters
            ),
        )
    except POLICY_COPY_ERRORS as error:
        raise _not_copyable(snapshot, error) from error


def store_policy_in_session(
    session: Session,
    plan: PolicyMigrationPlan,
    *,
    running_policyengine_version: str,
) -> StoredPolicy:
    """Store the planned policy and dynamic, or find the ones already stored.

    A whole API v1 policy is copied into API v2 and mapped to its API v1 ID by
    API v1's policy copy, which returns an existing copy. What the second mode
    keeps is stored on its own, with no API v1 ID mapping.
    """
    from policyengine_api.services.v2.dynamics.services import (
        create_resolved_dynamic,
    )
    from policyengine_api.services.v2.policies.services import (
        create_resolved_policy,
        mirror_legacy_policy_in_session,
    )

    try:
        if plan.kept_translation is None:
            copied = mirror_legacy_policy_in_session(
                session,
                plan.snapshot,
                running_policyengine_version=running_policyengine_version,
            )
            return StoredPolicy(
                policy_id=copied.policy_id, dynamic_id=copied.dynamic_id
            )
        policy = create_resolved_policy(session, plan.kept_translation.policy)
        dynamic = (
            None
            if plan.kept_translation.dynamic is None
            else create_resolved_dynamic(
                session, dynamic_creation_input(plan.kept_translation.dynamic)
            )
        )
    except POLICY_COPY_ERRORS as error:
        raise _not_copyable(plan.snapshot, error) from error
    return StoredPolicy(
        policy_id=policy.policy_id,
        dynamic_id=None if dynamic is None else dynamic.dynamic_id,
    )


def report_side_in_session(
    session: Session,
    plan: PolicyMigrationPlan,
    *,
    apply: bool,
    running_policyengine_version: str,
) -> PolicySide:
    """Return the report side an API v1 policy becomes: its policy and dynamic.

    A side whose policy keeps no value names no policy, and one with no model
    assumptions no dynamic, so API v1's current law names neither (C1 · 35, 9a).
    A dry run names the existing copy, or none for one a run would make.
    """
    if not plan.sets_policy_values and not plan.sets_dynamic_values:
        return PolicySide(policy_id=None, dynamic_id=None)
    if not apply:
        return PolicySide(
            policy_id=plan.existing_policy_id if plan.sets_policy_values else None,
            dynamic_id=plan.existing_dynamic_id,
        )
    stored = store_policy_in_session(
        session, plan, running_policyengine_version=running_policyengine_version
    )
    return PolicySide(
        policy_id=stored.policy_id if plan.sets_policy_values else None,
        dynamic_id=stored.dynamic_id,
    )


def household_copy_in_session(
    session: Session, snapshot: LegacyHouseholdSnapshot, *, apply: bool
) -> tuple[UUID | None, int | None]:
    """Return the API v1 household's copy and the year it calculates.

    A run finds or makes the copy. A dry run translates the household, to
    find the error a copy would raise, and names an existing copy or none.
    """
    from policyengine_api.services.v2.households.services import (
        mirror_legacy_household_in_session,
        normalize_creation_input,
    )

    try:
        if apply:
            copied = mirror_legacy_household_in_session(session, snapshot)
            return copied.household_id, read_household_default_year(
                session, copied.household_id
            )
        translated = normalize_creation_input(translate_legacy_household(snapshot))
    except HOUSEHOLD_COPY_ERRORS as error:
        msg = (
            f"API v1 household {snapshot.legacy_household_id} can't be copied: {error}"
        )
        raise SavedRecordMigrationRefusal(
            FailureReason.HOUSEHOLD_NOT_COPYABLE, msg
        ) from error
    mapping = read_legacy_household_mapping(
        session,
        country_id=snapshot.country_id,
        legacy_household_id=snapshot.legacy_household_id,
        lock=False,
    )
    if mapping is not None:
        # A mapping from another source fails the copy, so the dry run too.
        try:
            verify_legacy_household_mapping(
                mapping,
                fingerprint_version=LEGACY_HOUSEHOLD_FINGERPRINT_VERSION,
                fingerprint_sha256=legacy_household_fingerprint(snapshot),
            )
        except HOUSEHOLD_COPY_ERRORS as error:
            msg = (
                f"API v1 household {snapshot.legacy_household_id} can't be copied: "
                f"{error}"
            )
            raise SavedRecordMigrationRefusal(
                FailureReason.HOUSEHOLD_NOT_COPYABLE, msg
            ) from error
    return None if mapping is None else mapping.household_id, translated.default_year
