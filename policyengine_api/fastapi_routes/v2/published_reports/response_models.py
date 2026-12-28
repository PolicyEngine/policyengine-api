"""Strict HTTP response models for v2 published reports."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from policyengine_api.data.v2.models.published_reports import (
    PublishedImageMediaType,
)
from policyengine_api.fastapi_routes.v2.reports.response_models import (
    BudgetWindowReportItem,
    HouseholdReportItem,
    ReportItem,
    report_item,
)
from policyengine_api.fastapi_routes.v2.user_reports.response_models import (
    ReportValidationItem,
    SharedBaselineReformItem,
)
from policyengine_api.query_parameters import CountryId

if TYPE_CHECKING:
    from policyengine_api.services.v2.published_reports.types import (
        PublicationRead,
        PublishedImageRead,
        PublishedReportPage,
        PublishedReportRead,
    )


class StrictPublishedReportAPIModel(BaseModel):
    """Base for published-report responses; rejects unknown fields."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)


class MarkdownBlockItem(StrictPublishedReportAPIModel):
    """A section of Markdown the author wrote; render it without raw HTML."""

    type: Literal["markdown"]
    markdown: str


class CardHouseholdItem(StrictPublishedReportAPIModel):
    """The household a card shows.

    ``report_id`` is its household report's ID, ``run_id`` the run of that
    report whose results the card shows (``GET
    /v2/reports/{report_id}?run_id=``), and ``name`` what the page calls it.
    """

    report_id: UUID
    run_id: UUID
    name: str


class SideCalculationsItem(StrictPublishedReportAPIModel):
    """The calculation of each side of a household's run, by ID.

    ``GET /v2/household-run-calculations/{calculation_id}`` reads one.
    ``reform`` is null for a household report without a reform.
    """

    baseline: UUID
    reform: UUID | None


class CardChartItem(StrictPublishedReportAPIModel):
    """The chart a card draws of a household's run.

    ``variable`` is the variable drawn, ``across_earnings`` the calculations
    with the head's employment income varied, and ``at_own_earnings`` those
    at the household's own earnings, or null. API v2 checks that the first
    have axes and the second none, not which input varies or that both sides'
    axes are the same.
    """

    variable: str
    across_earnings: SideCalculationsItem
    at_own_earnings: SideCalculationsItem | None


class OutputBlockItem(StrictPublishedReportAPIModel):
    """One of the report's output cards, by app v3's key, and its layout.

    ``width`` is the width of the page's text, or half of it with the
    Markdown ``side_text`` beside the card; ``side_text`` is null for a
    full-width card. ``caption`` is a line of Markdown below the card, or
    null. ``household`` is the household the card shows, or null for a card
    of the published report itself. ``chart`` is the chart it draws, of the
    household's run or, on a published household report, of the page's own
    run; it is null for a card that draws none.
    """

    type: Literal["output"]
    output: str
    width: Literal["full", "half"]
    caption: str | None
    side_text: str | None
    household: CardHouseholdItem | None
    chart: CardChartItem | None


ContentBlockItem = Annotated[
    MarkdownBlockItem | OutputBlockItem, Field(discriminator="type")
]


class PublicationVersionItem(StrictPublishedReportAPIModel):
    """One run the published report has shown.

    ``run_id`` is a report run's ID, or a budget window's budget-window run's,
    and names the version: a page shows each run at most once.
    ``country_package_version`` and ``policyengine_version`` are the versions it
    ran on (a budget-window run's are its first year's, and none without a
    year), and ``published_at`` is when the page moved to it.
    """

    run_id: UUID
    country_package_version: str | None
    policyengine_version: str | None
    published_at: datetime


class PublishedImageItem(StrictPublishedReportAPIModel):
    """A published report's card image: its media type and SHA-256.

    ``sha256`` is the SHA-256 of the image's bytes in lower-case hexadecimal,
    the ETag of ``GET /v2/published-reports/{id}/image``.
    """

    media_type: PublishedImageMediaType
    sha256: str


class PublicationImageItem(PublishedImageItem):
    """A card image as its author stored it: its type, SHA-256, size and time.

    ``updated_at`` is when it was stored, which is also when its page last
    changed.
    """

    size_bytes: int
    updated_at: datetime

    @classmethod
    def from_read(cls, read: PublishedImageRead) -> PublicationImageItem:
        """Build the item from the service's read."""
        return cls.model_validate(read)


class PublicationItem(StrictPublishedReportAPIModel):
    """A published report as its owner reads it, with every version, newest first.

    ``user_report_id`` is the saved report's ID, and ``slug`` the page's current
    slug, the last part of its address. The newest version is the one the page
    shows. ``published_at`` is when it was first published, and ``updated_at``
    when any of it last changed, its card image included. ``image`` names the
    card image, or is null when the page has none. ``image_credit`` credits the
    card image, one line of plain text the page shows only while it has the
    image, or is null; with ``hide_header_image``, the image shows only on the
    research page's card, not at the top of the page.
    """

    user_report_id: UUID
    slug: str
    country_id: CountryId
    summary: str
    author_ids: list[str]
    tags: list[str]
    content: list[ContentBlockItem]
    show_past_versions: bool
    versions: list[PublicationVersionItem]
    published_at: datetime
    updated_at: datetime
    image: PublishedImageItem | None
    image_credit: str | None
    hide_header_image: bool

    @classmethod
    def from_read(cls, read: PublicationRead) -> PublicationItem:
        """Build the item from the service's read."""
        return cls.model_validate(read)


class PublishedSavedReportItem(StrictPublishedReportAPIModel):
    """The saved report's presentation: as a shared report shows it, without IDs.

    ``archived`` is the shared read's: true when the owner took the saved
    report out of their lists in app v3.
    """

    source_note: str | None
    validation: ReportValidationItem | None
    budget_window_years: int | None
    baseline_reform: SharedBaselineReformItem | None
    archived: bool


class PublishedReportItem(StrictPublishedReportAPIModel):
    """A published report as anyone reads it, without its owner.

    ``id`` is the saved report's ID, ``slug`` the page's current slug, the last
    part of its address, and ``title`` the saved report's name. ``version`` is
    the version read, and ``report`` the report with that version's run, as
    ``GET /v2/reports/{id}?run_id=`` answers it, labelled with the title.
    ``versions`` lists the versions a reader may open, newest first: every
    version while ``show_past_versions``, else only the newest. ``image`` names
    the page's card image, or is null when it has none. ``image_credit`` credits
    the card image, one line of plain text to show only while the page has the
    image, or is null; with ``hide_header_image``, show the image only on the
    research page's card, not at the top of the page.
    """

    id: UUID
    slug: str
    country_id: CountryId
    title: str | None
    summary: str
    author_ids: list[str]
    tags: list[str]
    content: list[ContentBlockItem]
    show_past_versions: bool
    saved_report: PublishedSavedReportItem
    version: PublicationVersionItem
    versions: list[PublicationVersionItem]
    published_at: datetime
    updated_at: datetime
    report: Annotated[
        ReportItem | HouseholdReportItem | BudgetWindowReportItem,
        Field(discriminator="kind"),
    ]
    image: PublishedImageItem | None
    image_credit: str | None
    hide_header_image: bool

    @classmethod
    def from_read(cls, read: PublishedReportRead) -> PublishedReportItem:
        """Build the item from the service's read, with its report's item."""
        return cls.model_validate(
            {
                "id": read.id,
                "slug": read.slug,
                "country_id": read.country_id,
                "title": read.title,
                "summary": read.summary,
                "author_ids": read.author_ids,
                "tags": read.tags,
                "content": read.content,
                "show_past_versions": read.show_past_versions,
                "saved_report": PublishedSavedReportItem.model_validate(
                    read.saved_report
                ),
                "version": PublicationVersionItem.model_validate(read.version),
                "versions": [
                    PublicationVersionItem.model_validate(version)
                    for version in read.versions
                ],
                "published_at": read.published_at,
                "updated_at": read.updated_at,
                "report": report_item(read.report),
                "image": (
                    None
                    if read.image is None
                    else PublishedImageItem.model_validate(read.image)
                ),
                "image_credit": read.image_credit,
                "hide_header_image": read.hide_header_image,
            }
        )


class PublishedReportCardItem(StrictPublishedReportAPIModel):
    """A published report as the research page's listing shows it, as a card.

    ``id`` is the saved report's ID, ``slug`` the page's current slug, the last
    part of its address, and ``title`` the saved report's name.
    ``report_data_last_modified`` is when the page last moved to a newer run; an
    edit of its text or card image doesn't change it. ``image`` names the card
    image (``GET /v2/published-reports/{id}/image``), or is null when the page
    has none.
    """

    id: UUID
    slug: str
    country_id: CountryId
    title: str | None
    summary: str
    author_ids: list[str]
    tags: list[str]
    report_data_last_modified: datetime
    image: PublishedImageItem | None


class PublishedReportPageResult(StrictPublishedReportAPIModel):
    """One page of a country's published reports, newest report data first.

    ``offset`` and ``limit`` echo the request; when ``has_more`` is true, ask
    for the next page with ``offset + limit``.
    """

    items: list[PublishedReportCardItem]
    offset: int
    limit: int
    has_more: bool

    @classmethod
    def from_page(cls, page: PublishedReportPage) -> PublishedReportPageResult:
        """Build the response page from the service's page."""
        return cls.model_validate(
            {
                "items": [
                    PublishedReportCardItem.model_validate(card) for card in page.items
                ],
                "offset": page.offset,
                "limit": page.limit,
                "has_more": page.has_more,
            }
        )


ResultT = TypeVar("ResultT")


class PublishedReportSuccessResponse(StrictPublishedReportAPIModel, Generic[ResultT]):
    """Success envelope: ``status`` "ok", a null ``message`` and the ``result``."""

    status: Literal["ok"] = "ok"
    message: None = None
    result: ResultT


class PublicationDetailResult(StrictPublishedReportAPIModel):
    """Result holding the owner's published report in ``item``."""

    item: PublicationItem


class PublicationImageDetailResult(StrictPublishedReportAPIModel):
    """Result holding the stored card image in ``item``."""

    item: PublicationImageItem


class PublishedReportDetailResult(StrictPublishedReportAPIModel):
    """Result holding a published report in ``item``."""

    item: PublishedReportItem


class PublicationDetailResponse(
    PublishedReportSuccessResponse[PublicationDetailResult]
):
    """Success response holding the owner's published report."""


class PublishedReportDetailResponse(
    PublishedReportSuccessResponse[PublishedReportDetailResult]
):
    """Success response holding a published report."""


class PublicationImageDetailResponse(
    PublishedReportSuccessResponse[PublicationImageDetailResult]
):
    """Success response holding the stored card image."""


class PublishedReportPageResponse(
    PublishedReportSuccessResponse[PublishedReportPageResult]
):
    """Success response holding a page of published reports as cards."""
