"""Framework-independent data exchanged by the user-report household link layers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any, Protocol

from pydantic import Field, StrictBool

from policyengine_api.query_parameters import ResourceId
from policyengine_api.services.v2.associations.types import StrictAssociationModel
from policyengine_api.services.v2.household_calculations.types import (
    NonEmptyVariableNames,
)

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from policyengine_api.services.v2.households.types import (
        NativeHouseholdCreation,
        NativeHouseholdCreationInput,
    )
    from policyengine_api.services.v2.identity.types import AccountPrincipal
    from policyengine_api.services.v2.simulation_service.types import (
        HouseholdReportCreationInput,
    )
    from policyengine_api.services.v2.stored_reports.types import StoredReportRead

# The years a link's household report may calculate, as the table checks them.
LinkYear = Annotated[
    int,
    Field(
        ge=1900,
        le=2200,
        description=(
            "The year the household report calculates: the economy report's "
            "year, or one year of the budget window"
        ),
    ),
]


class UserReportHouseholdCreateFields(StrictAssociationModel):
    """A user-household association to link to a society-wide user-report association.

    ``year`` is the year to calculate the household in: an economy report's
    own year, which may be left out, or one year of a budget window, which
    must be given. ``variables`` are the variables the household report
    calculates; null calculates every one. ``copy_into_year`` agrees to link
    a copy of the household moved into ``year`` when the household is of
    another year.
    """

    user_household_id: ResourceId
    year: LinkYear | None = None
    variables: NonEmptyVariableNames | None = None
    copy_into_year: StrictBool = False


class UserReportHouseholdUpdateInput(StrictAssociationModel):
    """The run of a link's household report that the link shows."""

    current_run_id: ResourceId


@dataclass(frozen=True)
class UserReportHouseholdRead:
    """One link as the service returns it.

    ``report_id`` is the household report calculated for the link and
    ``current_run_id`` the run of it the link shows. ``household_id`` is the
    household that report calculates: the user-household association's
    household, or its copy into ``year``.
    """

    id: UUID
    user_report_id: UUID
    user_household_id: UUID
    year: int
    report_id: UUID
    household_id: UUID
    current_run_id: UUID
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class UserReportHouseholdToStore:
    """The values of a new link, its owner and country those of both associations."""

    user_report_id: UUID
    user_household_id: UUID
    user_id: UUID
    country_id: str
    year: int
    report_id: UUID
    current_run_id: UUID


@dataclass(frozen=True)
class UserReportHouseholdCreation:
    """A link the request stored, or found already stored (``created`` False)."""

    item: UserReportHouseholdRead
    created: bool


@dataclass(frozen=True)
class HouseholdContent:
    """A household's default year and document, as the copy into a year reads them."""

    default_year: int | None
    household_data: dict[str, Any]


class HouseholdCopyRefusedError(ValueError):
    """The household can't be copied into the link's year; the message says why."""


@dataclass(frozen=True)
class ReportSide:
    """The policy and dynamic of one of a society-wide report's simulations."""

    policy_id: UUID | None
    dynamic_id: UUID | None


@dataclass(frozen=True)
class LinkedReport:
    """The report a user-report association names, as a link reads it.

    ``report_type`` is the report's ``type``. ``baseline`` and ``reform`` are
    its two simulations' policies and dynamics, each None when the report
    names no such simulation.
    """

    id: UUID
    report_type: str
    year: int | None
    budget_window_size: int | None
    baseline: ReportSide | None
    reform: ReportSide | None


@dataclass(frozen=True)
class LinkedAssociations:
    """What the two associations named when a link was requested.

    ``report_id`` is the user-report association's report and
    ``household_id`` the user-household association's household; a link is
    stored only while both still name them.
    """

    user_report_id: UUID
    report_id: UUID | None
    user_household_id: UUID
    household_id: UUID | None


@dataclass(frozen=True)
class LinkRequest:
    """A link checked against the rows read first, before anything is created.

    ``user_id`` owns both associations. The household report will calculate
    the household ``household_id`` in ``year`` under ``report``'s policies
    and dynamics, or ``household_copy``, its copy into ``year``, when it
    needs one (None when it doesn't).
    """

    user_id: UUID
    associations: LinkedAssociations
    report: LinkedReport
    year: int
    household_id: UUID
    household_copy: HouseholdContent | None


@dataclass(frozen=True)
class CreatedHouseholdReport:
    """A household report the simulation service created or joined, and its run."""

    report_id: UUID
    run_id: UUID
    household_id: UUID


class HouseholdReportCreator(Protocol):
    """Creates household reports through the simulation service.

    ``V2StoredReportService`` is one: it records the request for the
    requester's user and reads the report back with its run.
    """

    def create_report(
        self,
        report_input: HouseholdReportCreationInput,
        *,
        requester: AccountPrincipal | None = None,
    ) -> StoredReportRead:
        """Create the report, or join the identical stored one, and return it."""
        ...


class HouseholdCopyStore(Protocol):
    """Stores households, an identical one sharing the stored row."""

    def create_household(
        self, household_input: NativeHouseholdCreationInput
    ) -> NativeHouseholdCreation:
        """Store the household, or find the identical one already stored."""
        ...
