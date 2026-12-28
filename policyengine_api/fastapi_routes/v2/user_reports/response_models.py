"""Strict HTTP response models for v2 user-report associations."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from policyengine_api.query_parameters import CountryId

if TYPE_CHECKING:
    from policyengine_api.services.v2.user_reports.types import (
        SharedUserReportRead,
        UserReportPage,
        UserReportRead,
    )


class StrictUserReportAPIModel(BaseModel):
    """Base for user-report responses; rejects unknown fields."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)


class StoredSnapshotItem(BaseModel):
    """A stored v3 report snapshot as responses publish it.

    These shapes mirror the contract but not the input bounds: they ignore
    unknown keys and accept any stored length, count, or label, so a row saved
    under older or looser input rules still serializes and one row can never
    fail a list or an export.
    """

    model_config = ConfigDict(extra="ignore", from_attributes=True)


class ReportGrowthSettingsItem(StoredSnapshotItem):
    """How one indexed change in the report's reform grows, under app v3's names.

    ``path`` is the parameter path. ``growth`` is ``current_law`` or an
    index's parameter path, which moves the value set from one year on in
    later years. ``growth_start`` is the first year it moves, ``growth_base``
    the year the index is measured from, and ``growth_round_to`` and
    ``growth_round`` how grown values round; each is present only when set.
    """

    path: str
    growth: str
    # Optional rather than nullable: present only when set.
    growth_start: int | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    growth_base: int | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    growth_round_to: float | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    growth_round: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class ReportCalibrationWorstItem(StoredSnapshotItem):
    """The calibration target that one match fits worst, with its relative error."""

    name: str
    source: str
    geography: str
    relative_error: float | None = None


class ReportCalibrationMatchItem(StoredSnapshotItem):
    """One variable's calibration match: its targets, mean error and worst target."""

    variable: str
    depth: int
    ring: str
    target_count: int
    mean_abs_relative_error: float
    worst: ReportCalibrationWorstItem


class ReportCalibrationItem(StoredSnapshotItem):
    """Calibration results saved with a report, for one geography and data release."""

    release_id: str | None = None
    geography: str
    reached_count: int
    matches: list[ReportCalibrationMatchItem]


class ReportScorecardItem(StoredSnapshotItem):
    """The programs on the scorecard saved with a report's validation."""

    programs: list[str]


class ReportValidationItem(StoredSnapshotItem):
    """The validation snapshot saved with a report.

    It records when the report was matched and with which map model version,
    and optionally the calibration results and scorecard.
    """

    matched_at: str
    map_model_version: str
    calibration: ReportCalibrationItem | None = None
    scorecard: ReportScorecardItem | None = None


class UserReportItem(StrictUserReportAPIModel):
    """A report saved by a user, with the user's name, notes and saved presentation.

    ``report_id`` is the detailed-save report it shows, and
    ``legacy_report_id`` the v1 report output; one of them is set, and only
    saved reports the production migration wrote hold both. ``user_policy_id`` is
    the user's saved reform the report was run from, and
    ``baseline_user_policy_id`` the saved reform it was compared with instead of
    current law; each is null when not set or once that reform is deleted.
    ``budget_window_years`` is null for a report without a budget window.
    ``current_run_id`` is the run of the detailed-save report the saved
    report's page shows, as ``GET /v2/reports/{id}?run_id=`` takes it: one of
    its report runs, or a budget window's budget-window run; null when it has
    none yet, which a saved report naming only a v1 report output never has.
    ``provisions`` holds the growth settings of each indexed change in the
    report's reform, which app v3 reads to reopen the change as indexed; a
    policy keeps only the yearly values that growth gives. It is temporary:
    the settings will move into policies. ``user_id`` is null only for a team
    report, which only the team-report routes answer.
    ``owner_chooses_run`` is true when the saved report's runs change only
    when its owner chooses: app v3 doesn't re-run it by itself, and its owner
    chooses the run its link shows. It is set when the saved report is
    created, or for one saved before API v1 recorded it, when that began,
    and never changes: true for an author's or admin's, a team report, or a
    copy of a saved report where it is true.
    ``copied_from_user_report_id`` is the user-report association it was
    copied from; null for one that isn't a copy, whose source was deleted, or
    that was saved before API v1 recorded sources.
    ``archived`` is true when the owner took the saved report out of their
    lists in app v3; the association, the report and their links stay, and
    app v3 shows on the report's page, to every reader, that it is archived.
    Every saved report starts false, and a team report's is always false.
    ``show_households`` is true while the owner shows the households linked to
    the saved report at its link: ``GET /v2/shared-reports/{id}`` then lists
    them. Every saved report starts false, a copy too. It has no effect on a
    household report, a team report, or one naming only a v1 report output,
    which have no linked households.
    """

    id: UUID
    country_id: CountryId
    user_id: UUID | None
    report_id: UUID | None
    legacy_report_id: int | None
    name: str | None
    description: str | None
    user_policy_id: UUID | None
    baseline_user_policy_id: UUID | None
    source_note: str | None
    provisions: list[ReportGrowthSettingsItem] | None
    validation: ReportValidationItem | None
    budget_window_years: int | None
    last_run_at: datetime | None
    current_run_id: UUID | None
    owner_chooses_run: bool
    copied_from_user_report_id: UUID | None
    archived: bool
    show_households: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_read(cls, item: UserReportRead) -> UserReportItem:
        """Build the response item by validating the service read record's fields."""
        return cls.model_validate(item)


class SharedBaselineReformItem(StrictUserReportAPIModel):
    """The saved reform a shared report was compared with, named but not linked."""

    name: str | None


class SharedReportHouseholdItem(StrictUserReportAPIModel):
    """A household linked to a user-report association, without the owner's IDs.

    A shared report lists them while its owner shows them. ``id`` is the
    link's. ``name`` is the user-household association's name and ``year`` the
    year the household is calculated in: the economy report's year, or one
    year of the budget window. ``report_id`` is the household report
    calculated for the link, which ``GET /v2/reports/{report_id}`` reads,
    ``household_id`` the household that report calculates, and
    ``current_run_id`` the run of it the page shows.
    """

    id: UUID
    name: str | None
    year: int
    report_id: UUID
    household_id: UUID
    current_run_id: UUID


class SharedUserReportItem(StrictUserReportAPIModel):
    """A saved report as anyone holding its link reads it.

    ``report_id`` is the detailed-save report it shows, and
    ``legacy_report_id`` the v1 report output; one of them is set.
    ``current_run_id`` is the run of the detailed-save report its page shows,
    and ``provisions`` the growth settings of its reform's indexed changes, as
    on the owner's read. ``households`` are the households linked to the
    user-report association, in the order they were added, while its owner
    shows them, and empty otherwise.
    ``owner_chooses_run`` and ``archived`` are as on the owner's read: app v3
    shows an archived report's page to every reader, saying it is archived.
    The saved report it may be a copy of is left out.
    """

    id: UUID
    country_id: CountryId
    report_id: UUID | None
    legacy_report_id: int | None
    name: str | None
    source_note: str | None
    provisions: list[ReportGrowthSettingsItem] | None
    validation: ReportValidationItem | None
    budget_window_years: int | None
    baseline_reform: SharedBaselineReformItem | None
    last_run_at: datetime | None
    current_run_id: UUID | None
    owner_chooses_run: bool
    archived: bool
    created_at: datetime
    updated_at: datetime
    households: list[SharedReportHouseholdItem]

    @classmethod
    def from_read(cls, item: SharedUserReportRead) -> SharedUserReportItem:
        """Build the shared item by validating the service read record's fields."""
        return cls.model_validate(item)


class SharedUserReportDetailResult(StrictUserReportAPIModel):
    """Result holding one shared report in ``item``."""

    item: SharedUserReportItem


class UserReportDetailResult(StrictUserReportAPIModel):
    """Result holding one user-report association in ``item``."""

    item: UserReportItem


class UserReportPageResult(StrictUserReportAPIModel):
    """One page of user-report associations, oldest first.

    ``offset`` and ``limit`` echo the request; when ``has_more`` is true, ask
    for the next page with ``offset + limit``.
    """

    items: list[UserReportItem]
    offset: int
    limit: int
    has_more: bool

    @classmethod
    def from_page(cls, page: UserReportPage) -> UserReportPageResult:
        """Build the response page from a service page, converting each item."""
        return cls(
            items=[UserReportItem.from_read(item) for item in page.items],
            offset=page.offset,
            limit=page.limit,
            has_more=page.has_more,
        )


ResultT = TypeVar("ResultT")


class UserReportSuccessResponse(StrictUserReportAPIModel, Generic[ResultT]):
    """Success envelope: ``status`` "ok", a null ``message`` and the ``result``."""

    status: Literal["ok"] = "ok"
    message: None = None
    result: ResultT


class UserReportDetailResponse(UserReportSuccessResponse[UserReportDetailResult]):
    """Success response holding one user-report association."""


class UserReportPageResponse(UserReportSuccessResponse[UserReportPageResult]):
    """Success response holding one page of user-report associations."""


class SharedUserReportDetailResponse(
    UserReportSuccessResponse[SharedUserReportDetailResult]
):
    """Success response holding one shared report."""
