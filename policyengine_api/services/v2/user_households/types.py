"""Framework-independent data exchanged by v2 user-household layers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic import Field, model_validator

from policyengine_api.query_parameters import CountryId, ResourceId, UserId
from policyengine_api.services.v2.associations.types import (
    AssociationDescription,
    AssociationName,
    StrictAssociationModel,
)

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID


class StrictUserHouseholdInput(StrictAssociationModel):
    """Reject fields outside the reviewed user-household contract."""


class UserHouseholdCreateFields(StrictUserHouseholdInput):
    """Caller-supplied association fields; the owner comes from the session."""

    country_id: CountryId
    household_id: ResourceId
    name: AssociationName | None = None
    description: AssociationDescription | None = None


class UserHouseholdCreationInput(StrictUserHouseholdInput):
    """Complete persisted association values, including the resolved owner."""

    country_id: CountryId
    user_id: UserId
    household_id: ResourceId
    name: AssociationName | None = None
    description: str | None = None


class UserHouseholdUpdateInput(StrictUserHouseholdInput):
    """A partial update of a saved household; only supplied fields are changed.

    At least one field must be supplied. ``household_id`` points the association
    at another v2 household and clears its v1 reference, which no longer
    describes the saved household. It can't be set to null. ``archived`` true
    takes the household out of the owner's lists in app v3 and false brings
    it back; it can't be set to null either.
    """

    household_id: ResourceId | None = None
    name: AssociationName | None = None
    description: AssociationDescription | None = None
    archived: bool | None = Field(
        default=None,
        description=(
            "True takes the saved household out of its owner's lists in app v3, and "
            "false brings it back; null is refused."
        ),
    )

    @model_validator(mode="after")
    def require_valid_supplied_field(self) -> UserHouseholdUpdateInput:
        """Require a supplied field, and reject an explicit null id or flag."""
        if not self.model_fields_set:
            msg = (
                "At least one of household_id, name, description, or archived "
                "must be supplied"
            )
            raise ValueError(msg)
        for non_null_field in ("archived", "household_id"):
            if (
                non_null_field in self.model_fields_set
                and getattr(self, non_null_field) is None
            ):
                msg = f"{non_null_field} must not be null"
                raise ValueError(msg)
        return self


@dataclass(frozen=True)
class UserHouseholdRead:
    """A stored user-household association as the service returns it to routes."""

    id: UUID
    country_id: str
    user_id: UUID
    household_id: UUID | None
    legacy_household_id: int | None
    name: str | None
    description: str | None
    archived: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class UserHouseholdFilter:
    """Which of the caller's saved households a listing keeps.

    ``household_id`` keeps links to one v2 household and ``legacy_household_id``
    links to one v1 household; with neither, every saved household is kept.
    """

    household_id: UUID | None = None
    legacy_household_id: int | None = None


@dataclass(frozen=True)
class UserHouseholdListing:
    """One page of a user's associations to read, optionally for one household.

    ``household_id`` names a v2 household and ``legacy_household_id`` a v1 one.
    """

    country_id: str
    user_id: UUID
    household_id: UUID | None
    offset: int
    limit: int
    legacy_household_id: int | None = None


@dataclass(frozen=True)
class UserHouseholdPage:
    """One page of associations in creation order; ``has_more`` says if more follow."""

    items: tuple[UserHouseholdRead, ...]
    offset: int
    limit: int
    has_more: bool
