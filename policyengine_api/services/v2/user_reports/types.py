"""Framework-independent data exchanged by v2 user-report layers."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import (
    AwareDatetime,
    Field,
    JsonValue,
    StrictBool,
    StringConstraints,
    model_validator,
)

from policyengine_api.query_parameters import CountryId, ResourceId, UserId
from policyengine_api.services.v2.associations.types import (
    AssociationDescription,
    AssociationName,
    FiniteJsonValue,
    StrictAssociationModel,
)
from policyengine_api.services.v2.legacy_refs.types import LegacyRecordId
from policyengine_api.utils.budget_window import BUDGET_WINDOW_MAX_YEARS

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from policyengine_api.data.v2.models.reports import ReportType
    from policyengine_api.services.v2.identity.types import UserReportOwner

MAXIMUM_PROVISIONS_BYTES = 64 * 1024
REPORT_SOURCE_NOTE_MAX_LENGTH = 10_000
MAXIMUM_CALIBRATION_MATCHES = 500
MAXIMUM_SCORECARD_PROGRAMS = 200
IsoDate = Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")]
ReportSourceNote = Annotated[
    str, StringConstraints(max_length=REPORT_SOURCE_NOTE_MAX_LENGTH)
]
# A window of one year is the report itself, so it is stored as no window.
BudgetWindowYears = Annotated[int, Field(ge=2, le=BUDGET_WINDOW_MAX_YEARS)]
ShortText = Annotated[str, StringConstraints(max_length=64)]
LabelText = Annotated[str, StringConstraints(max_length=255)]
LongLabelText = Annotated[str, StringConstraints(max_length=1024)]


class StrictUserReportModel(StrictAssociationModel):
    """Reject fields outside the reviewed user-report contract."""


class ReportProvisionInterval(StrictUserReportModel):
    """One dated value in a provision's schedule, from ``start_date`` to ``end_date``.

    Dates are ``YYYY-MM-DD`` strings and ``value`` is any finite JSON value.
    ``parameter`` is optional.
    """

    # The contract makes this key optional rather than nullable.
    parameter: str | None = Field(default=None, exclude_if=lambda value: value is None)
    start_date: IsoDate
    end_date: IsoDate
    value: FiniteJsonValue


class ReportProvision(StrictUserReportModel):
    """One change in the report's reform, as app v3 sends it.

    ``path`` is the parameter path. ``growth`` says how a value set from one
    year on moves in later years (``fixed``, ``current_law`` or an index's
    parameter path); the other ``growth_*`` fields say when it moves and how
    grown values round. They are absent for a hand-set schedule.

    A saved report keeps only an indexed change's ``path`` and growth settings.
    App v3 builds from before D1 · 5 also send the change's readable label
    (``breadcrumb``), ``unit``, baseline and reform values and dated schedule
    (``intervals``), which are checked and discarded.
    """

    path: str
    breadcrumb: str | None = None
    unit: str | None = None
    baseline_value: FiniteJsonValue = None
    value: FiniteJsonValue = None
    intervals: list[ReportProvisionInterval] | None = None
    # How a value set from one year on moves after it: 'fixed',
    # 'current_law', or an index's parameter path. The rest say when it
    # moves and how grown values round. Absent for a hand-set schedule.
    growth: LongLabelText | None = None
    growth_start: int | None = None
    growth_base: int | None = None
    growth_round_to: float | None = None
    growth_round: Literal["nearest", "down", "up"] | None = None


class ReportCalibrationWorst(StrictUserReportModel):
    """The calibration target a match fits worst, with its source and geography."""

    name: LongLabelText
    source: LongLabelText
    geography: ShortText
    relative_error: float | None = None


class ReportCalibrationMatch(StrictUserReportModel):
    """Calibration of one variable: how closely its targets are met.

    ``ring`` is ``primary``, ``mechanism`` or ``downstream``.
    ``mean_abs_relative_error`` is averaged over the variable's ``target_count``
    targets, and ``worst`` is the target with the largest error.
    """

    variable: LabelText
    depth: int
    ring: Literal["primary", "mechanism", "downstream"]
    target_count: int
    mean_abs_relative_error: float
    worst: ReportCalibrationWorst


class ReportCalibration(StrictUserReportModel):
    """Calibration results for one geography, with at most 500 variable matches."""

    release_id: LabelText | None = None
    geography: ShortText
    reached_count: int
    matches: Annotated[
        list[ReportCalibrationMatch],
        Field(max_length=MAXIMUM_CALIBRATION_MATCHES),
    ]


class ReportScorecard(StrictUserReportModel):
    """The programs on the report's validation scorecard, at most 200 names."""

    programs: Annotated[list[LabelText], Field(max_length=MAXIMUM_SCORECARD_PROGRAMS)]


class ReportValidation(StrictUserReportModel):
    """The validation snapshot saved with a report.

    ``calibration`` and ``scorecard`` are optional, and the stored snapshot keeps
    only the keys supplied.
    """

    matched_at: ShortText
    map_model_version: LabelText
    calibration: ReportCalibration | None = None
    scorecard: ReportScorecard | None = None


StoredJSONObject = dict[str, JsonValue]
# The keys of a change's growth settings, under the names app v3 sends, and
# the JSON types each holds.
GROWTH_SETTING_TYPES: dict[str, tuple[type, ...]] = {
    "growth": (str,),
    "growth_start": (int,),
    "growth_base": (int,),
    "growth_round_to": (int, float),
    "growth_round": (str,),
}
GROWTH_SETTING_KEYS = tuple(GROWTH_SETTING_TYPES)


def _grows_with_an_index(growth: object) -> bool:
    """Say whether ``growth`` moves a value with an index or with current law."""
    return isinstance(growth, str) and growth not in {"", "fixed"}


def stored_growth_settings(
    provisions: list[ReportProvision] | None,
) -> list[StoredJSONObject] | None:
    """Return the growth settings a saved report keeps of a request's changes.

    Each indexed change gives its ``path`` and the growth keys it sets. A change
    held fixed, or with no growth, gives nothing, and values, labels and dated
    schedules are discarded. A request that sends no list keeps none.
    """
    if provisions is None:
        return None
    return [
        provision.model_dump(
            mode="json", include={"path", *GROWTH_SETTING_KEYS}, exclude_none=True
        )
        for provision in provisions
        if _grows_with_an_index(provision.growth)
    ]


def _holds_json_type(value: object, expected_types: tuple[type, ...]) -> bool:
    """Say whether a stored value holds one of ``expected_types``.

    A boolean is not a number here, and a number for a float key must convert
    to a finite float, as the response item requires.
    """
    if isinstance(value, bool) or not isinstance(value, expected_types):
        return False
    if float in expected_types and isinstance(value, int | float):
        try:
            return math.isfinite(value)
        except OverflowError:
            return False
    return True


def _stored_growth_settings_of(item: object) -> StoredJSONObject | None:
    """Return a stored item's ``path`` and the growth keys it sets, or None.

    An item has settings when it is an object with a string ``path`` and an
    indexed ``growth``, and every growth key it sets holds its JSON type
    (``_holds_json_type``).
    """
    if not isinstance(item, dict) or not isinstance(item.get("path"), str):
        return None
    if not _grows_with_an_index(item.get("growth")):
        return None
    settings: StoredJSONObject = {"path": item["path"]}
    for key, expected_types in GROWTH_SETTING_TYPES.items():
        value = item.get(key)
        if value is None:
            continue
        if not _holds_json_type(value, expected_types):
            return None
        settings[key] = value
    return settings


def indexed_growth_settings(stored: object) -> list[StoredJSONObject] | None:
    """Read a saved report's ``provisions`` down to its growth settings.

    Rows saved before D1 · 5 hold full copies of the reform's changes, each as
    the request gave it, so a read keeps each indexed change's ``path`` and the
    growth keys it sets, and skips every other item. A column that holds no
    list gives no settings, so one row can never fail a list or an export.
    """
    if not isinstance(stored, list):
        return None
    return [
        settings
        for item in stored
        if (settings := _stored_growth_settings_of(item)) is not None
    ]


def require_provisions_within_cap(provisions: list[ReportProvision] | None) -> None:
    """Refuse provisions over 64 KiB serialized, as saves always have."""
    if provisions is None:
        return
    supplied = [
        provision.model_dump(mode="json", exclude_unset=True)
        for provision in provisions
    ]
    encoded = json.dumps(supplied, separators=(",", ":"), ensure_ascii=False)
    if len(encoded.encode("utf-8")) > MAXIMUM_PROVISIONS_BYTES:
        msg = "provisions must not exceed 64 KiB when serialized"
        raise ValueError(msg)


def stored_validation(
    validation: ReportValidation | None,
) -> StoredJSONObject | None:
    """Serialize the validation snapshot with only the keys supplied, or return None."""
    if validation is None:
        return None
    return validation.model_dump(mode="json", exclude_unset=True)


class _ReportPresentationFields(StrictUserReportModel):
    name: AssociationName | None = None
    description: AssociationDescription | None = None
    source_note: ReportSourceNote | None = None
    provisions: list[ReportProvision] | None = Field(
        default=None,
        description=(
            "The changes in the report's reform. The saved report keeps the "
            "path and growth settings of each indexed change; other changes, "
            "values, labels and dated schedules are checked, then discarded."
        ),
    )
    validation: ReportValidation | None = None
    budget_window_years: BudgetWindowYears | None = None
    last_run_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def bound_provisions(self) -> _ReportPresentationFields:
        require_provisions_within_cap(self.provisions)
        return self


def _require_report_reference(
    report_id: object | None, legacy_report_id: object | None
) -> None:
    if report_id is None and legacy_report_id is None:
        msg = "A saved report needs a report_id or legacy_report_id"
        raise ValueError(msg)


class UserReportCreateFields(_ReportPresentationFields):
    """Caller-supplied fields; the owner comes from the request credential.

    The saved report names a detailed-save report of the country
    (``report_id``) or a v1 report output (``legacy_report_id``); a request
    naming both is refused, since v1 report numbers are not connected to
    detailed-save reports. ``current_run_id`` is the run of the detailed-save
    report the saved report's page shows: one of its report runs, or a budget
    window's budget-window run; none when left out.
    ``copied_from_user_report_id`` names the user-report association a copy
    is made from, whoever owns it, which must be in the same country and name
    the same report when the copy is made; the copy's ``owner_chooses_run``
    follows it.
    """

    country_id: CountryId
    report_id: ResourceId | None = None
    legacy_report_id: LegacyRecordId | None = None
    user_policy_id: ResourceId | None = None
    baseline_user_policy_id: ResourceId | None = None
    current_run_id: ResourceId | None = None
    copied_from_user_report_id: ResourceId | None = Field(
        default=None,
        description=(
            "The user-report association this one is a copy of, of any "
            "owner, which must be in the same country (422 otherwise) and name "
            "the same report (400 otherwise). The copy's owner_chooses_run is "
            "true when that association's is."
        ),
    )

    @model_validator(mode="after")
    def require_report_reference(self) -> UserReportCreateFields:
        """Require a report_id or a legacy_report_id."""
        _require_report_reference(self.report_id, self.legacy_report_id)
        return self


class UserReportCreationInput(StrictUserReportModel):
    """Complete persisted association values, including the resolved owner.

    A user's association has a ``user_id``; a team report has none, and
    ``created_by_client_id`` is the Auth0 client ID of the server that
    created it. ``owner_chooses_run`` says that its runs change only when its
    owner chooses, and ``copied_from_user_report_id`` names the association
    it is a copy of.
    """

    country_id: CountryId
    user_id: UserId | None
    created_by_client_id: str | None = None
    report_id: ResourceId | None = None
    legacy_report_id: LegacyRecordId | None = None
    name: AssociationName | None = None
    description: str | None = None
    user_policy_id: ResourceId | None = None
    baseline_user_policy_id: ResourceId | None = None
    source_note: str | None = None
    provisions: list[StoredJSONObject] | None = None
    validation: StoredJSONObject | None = None
    budget_window_years: int | None = None
    last_run_at: AwareDatetime | None = None
    current_report_run_id: ResourceId | None = None
    current_budget_window_run_id: ResourceId | None = None
    owner_chooses_run: bool
    copied_from_user_report_id: ResourceId | None = None


@dataclass(frozen=True)
class UserReportCreator:
    """Who a new user-report association belongs to, and whether that flags it.

    ``owner_chooses_run`` is true for a team report and for an author's or
    admin's association, by the creator's type when it is created.
    """

    owner: UserReportOwner
    owner_chooses_run: bool


class UserReportUpdateInput(_ReportPresentationFields):
    """A partial update of a saved report; only supplied fields change.

    At least one field must be supplied. ``report_id`` repoints the saved
    report to another detailed-save report and ``legacy_report_id`` to another
    v1 report output. Neither can be set to null. An update naming a
    detailed-save report clears the ``legacy_report_id`` of a saved report
    that names an API v1 report output, alone or beside another detailed-save
    report (as the production migration left it); one naming the report that
    migration gave it keeps both. The saved-reform links are cleared with
    null, and so is ``current_run_id``, the run of the detailed-save report
    the page shows.
    ``provisions`` replaces the growth settings the saved report keeps, and
    null clears them. ``archived`` true takes the saved report out of its
    owner's lists in app v3 and false brings it back; it can't be set to null,
    and a team report, which has no owner, refuses it. ``show_households``
    says whether the saved report's link lists its households, and can't be
    set to null.
    """

    report_id: ResourceId | None = None
    legacy_report_id: LegacyRecordId | None = None
    user_policy_id: ResourceId | None = None
    baseline_user_policy_id: ResourceId | None = None
    current_run_id: ResourceId | None = None
    archived: bool | None = Field(
        default=None,
        description=(
            "True takes the saved report out of its owner's lists in app v3, and "
            "false brings it back; null is refused. A team report can't be "
            "archived (400)."
        ),
    )
    show_households: StrictBool | None = Field(
        default=None,
        description=(
            "True lists the households linked to the saved report at its link, "
            "to anyone who has it (GET /v2/shared-reports/{association_id}), and "
            "false hides them; null is refused."
        ),
    )

    @model_validator(mode="after")
    def require_valid_supplied_field(self) -> UserReportUpdateInput:
        """Require a supplied field and reject a null report reference or flag."""
        mutable_fields = {
            "report_id",
            "legacy_report_id",
            "name",
            "description",
            "user_policy_id",
            "baseline_user_policy_id",
            "source_note",
            "provisions",
            "validation",
            "budget_window_years",
            "last_run_at",
            "current_run_id",
            "archived",
            "show_households",
        }
        supplied = self.model_fields_set.intersection(mutable_fields)
        if not supplied:
            msg = "At least one mutable user-report field must be supplied"
            raise ValueError(msg)
        for non_null_field in (
            "archived",
            "legacy_report_id",
            "report_id",
            "show_households",
        ):
            if non_null_field in supplied and getattr(self, non_null_field) is None:
                msg = f"{non_null_field} must not be null"
                raise ValueError(msg)
        return self


@dataclass(frozen=True)
class UserReportRead:
    """A stored user-report association as the service returns it to its owner.

    Unlike SharedUserReportRead, it includes the owner, the description and the
    owner's saved-reform links; a team report has no owner (``user_id``
    None) and no saved-reform links. ``current_run_id`` is the run of the
    detailed-save report the saved report's page shows, or None.
    ``provisions`` holds the growth settings of each indexed change in the
    report's reform (``indexed_growth_settings``), or None.
    ``owner_chooses_run`` says that its runs change only when its owner
    chooses, and ``copied_from_user_report_id`` names the association it is a
    copy of, or None. ``archived`` says whether its owner took it out of their
    lists in app v3; a team report's is always false. ``show_households`` says
    whether its link lists the households linked to it.
    """

    id: UUID
    country_id: str
    user_id: UUID | None
    report_id: UUID | None
    legacy_report_id: int | None
    name: str | None
    description: str | None
    user_policy_id: UUID | None
    baseline_user_policy_id: UUID | None
    source_note: str | None
    provisions: list[StoredJSONObject] | None
    validation: StoredJSONObject | None
    budget_window_years: int | None
    last_run_at: datetime | None
    current_run_id: UUID | None
    owner_chooses_run: bool
    copied_from_user_report_id: UUID | None
    archived: bool
    show_households: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class SharedBaselineReformRead:
    """The saved reform a shared report was compared with, by name only."""

    name: str | None


@dataclass(frozen=True)
class SharedReportHouseholdRead:
    """A household linked to a user-report association, as its link's reader sees it.

    ``id`` is the link row's. ``name`` is the user-household association's
    name and ``year`` the year the household is calculated in.
    ``report_id`` is the household report calculated for the link,
    ``household_id`` the household that report calculates, and
    ``current_run_id`` the run of it the page shows. The owner's user and
    user-household association IDs are left out.
    """

    id: UUID
    name: str | None
    year: int
    report_id: UUID
    household_id: UUID
    current_run_id: UUID


@dataclass(frozen=True)
class SharedUserReportRead:
    """What anyone holding a saved report's link may read.

    The owner and the owner's saved-reform IDs stay private; the reform the
    report was compared with is named instead of linked. ``current_run_id`` is
    the run of the detailed-save report the saved report's page shows, and
    ``provisions`` the growth settings of each indexed change in its reform.
    ``households`` are the households linked to the user-report association,
    in the order they were added, while its owner shows them at its link, and
    empty otherwise. A published report's read, which answers no
    ``households``, leaves them empty here whatever the owner chose.
    ``owner_chooses_run`` says that its runs change only when its owner
    chooses, and ``archived`` whether its owner took it out of their lists in
    app v3; the association it may be a copy of stays private.
    """

    id: UUID
    country_id: str
    report_id: UUID | None
    legacy_report_id: int | None
    name: str | None
    source_note: str | None
    provisions: list[StoredJSONObject] | None
    validation: StoredJSONObject | None
    budget_window_years: int | None
    baseline_reform: SharedBaselineReformRead | None
    last_run_at: datetime | None
    current_run_id: UUID | None
    owner_chooses_run: bool
    archived: bool
    created_at: datetime
    updated_at: datetime
    households: tuple[SharedReportHouseholdRead, ...] = ()


@dataclass(frozen=True)
class NamedReport:
    """The detailed-save report a saved report names, as a write checks it.

    ``type`` is the report's stored ``reports.type``: a budget window's runs
    are budget-window runs, any other report's report runs.
    ``budget_window_size`` is the report's window, which the saved report's
    ``budget_window_years`` must agree with.
    """

    id: UUID
    type: ReportType
    budget_window_size: int | None


@dataclass(frozen=True)
class UserReportListing:
    """One page of a user's associations to read.

    ``legacy_report_id`` keeps only those naming that v1 report output, and
    ``user_household_id`` only those that include that user-household
    association of the user's.
    """

    country_id: str
    user_id: UUID
    legacy_report_id: int | None
    offset: int
    limit: int
    user_household_id: UUID | None = None


@dataclass(frozen=True)
class UserReportPage:
    """One page of associations in creation order; ``has_more`` says if more follow."""

    items: tuple[UserReportRead, ...]
    offset: int
    limit: int
    has_more: bool
