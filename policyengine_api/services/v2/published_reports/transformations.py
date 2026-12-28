"""Conversions between published-report rows, inputs and reads."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import TypeAdapter

from policyengine_api.data.v2.models.published_reports import (
    PublishedImageMediaType,
)
from policyengine_api.services.v2.published_reports.types import (
    CardIdentity,
    ContentBlock,
    MarkdownBlock,
    OutputBlock,
    PublicationRead,
    PublicationVersionRead,
    PublishedImageFile,
    PublishedImageRead,
    PublishedImageSummary,
    PublishedImageSummaryRow,
    PublishedReportCardRead,
    PublishedReportPage,
    PublishedReportRead,
    PublishedRun,
    PublishedSavedReportRead,
    ShownRun,
    VersionCard,
    card_identity,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from policyengine_api.data.v2.models import PublishedReport, ReportRun
    from policyengine_api.data.v2.models.reports import ReportType
    from policyengine_api.services.v2.published_reports.types import (
        PublicationFields,
        PublicationUpdateInput,
        PublishedImageRow,
        PublishedReportCardRow,
        ShownVersions,
    )
    from policyengine_api.services.v2.stored_reports.types import StoredReportRead
    from policyengine_api.services.v2.user_reports.types import SharedUserReportRead


# Stored content is written from checked blocks; reading it back types it.
_STORED_CONTENT = TypeAdapter(list[ContentBlock])
# The database checks a stored card image's type; reading it back types it.
_STORED_MEDIA_TYPE: TypeAdapter[PublishedImageMediaType] = TypeAdapter(
    PublishedImageMediaType
)


def stored_content(stored: list[dict[str, Any]]) -> list[MarkdownBlock | OutputBlock]:
    """Return a published report's stored content as its blocks."""
    return _STORED_CONTENT.validate_python(stored)


def content_rows(
    content: Sequence[MarkdownBlock | OutputBlock],
) -> list[dict[str, Any]]:
    """Return a page's blocks as its row stores them.

    IDs are text, and a field that is None is left out: reading the row back
    gives it, and a card without a household or a chart is stored as it was
    before cards could have them.
    """
    return [block.model_dump(mode="json", exclude_none=True) for block in content]


def household_cards(
    content: Sequence[MarkdownBlock | OutputBlock],
) -> list[OutputBlock]:
    """Return the cards that name a household or draw a chart, in page order."""
    return [
        block
        for block in content
        if isinstance(block, OutputBlock)
        and (block.household is not None or block.chart is not None)
    ]


def version_cards(
    content: Sequence[MarkdownBlock | OutputBlock],
) -> list[VersionCard]:
    """Return the household run and the chart each of a version's cards shows."""
    return [
        VersionCard(
            output=card.output,
            household_report_id=(
                None if card.household is None else card.household.report_id
            ),
            household_run_id=None if card.household is None else card.household.run_id,
            chart=card.chart,
        )
        for card in household_cards(content)
    ]


def _aware(moment: datetime) -> datetime:
    """Return a stored time in UTC; SQLite returns it without its zone."""
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def publication_values(fields: PublicationFields) -> dict[str, Any]:
    """Return a published report's column values from an author's fields."""
    return {
        "slug": fields.slug,
        "summary": fields.summary,
        "author_ids": list(fields.author_ids),
        "tags": list(fields.tags),
        "content": content_rows(fields.content),
        "show_past_versions": fields.show_past_versions,
        "image_credit": fields.image_credit,
        "hide_header_image": fields.hide_header_image,
    }


def publication_update_values(edit: PublicationUpdateInput) -> dict[str, Any]:
    """Return the column values an edit sets: the fields it sends.

    ``image_credit`` sent as null sets its column to null, which removes the
    card image's credit; the edit's check refuses null for every other field.
    """
    values = edit.model_dump(include=edit.model_fields_set)
    if "content" in values:
        values["content"] = content_rows(edit.content or [])
    return values


def changed_slug_values(publication: PublishedReport, slug: str) -> dict[str, Any]:
    """Return the column values that move a page to another slug.

    The slug it has goes first in ``earlier_slugs``, and the new one leaves
    that list when the page had it before. The list is a new one: SQLAlchemy
    doesn't notice a change inside the stored one.
    """
    return {
        "slug": slug,
        "earlier_slugs": [
            publication.slug,
            *(earlier for earlier in publication.earlier_slugs if earlier != slug),
        ],
    }


def published_run(report_type: ReportType, run_id: UUID) -> PublishedRun:
    """Return the run a version shows: a budget window's is a budget-window run."""
    if report_type == "budget_window":
        return PublishedRun(budget_window_run_id=run_id)
    return PublishedRun(report_run_id=run_id)


def run_values(run: PublishedRun, *, published_at: datetime) -> dict[str, Any]:
    """Return the column values of the run a page shows from ``published_at`` on."""
    return {
        "report_run_id": run.report_run_id,
        "budget_window_run_id": run.budget_window_run_id,
        "run_published_at": published_at,
    }


def _current_run(publication: PublishedReport) -> ShownRun:
    """Return the run a page shows now, which the database requires it to have."""
    run_id = publication.report_run_id or publication.budget_window_run_id
    if run_id is None:
        msg = f"Published report {publication.user_report_id} names no run"
        raise ValueError(msg)
    return ShownRun(run_id=run_id, published_at=_aware(publication.run_published_at))


def moved_run_values(
    publication: PublishedReport,
    run: PublishedRun,
    *,
    content: Sequence[MarkdownBlock | OutputBlock] | None,
    moved_at: datetime,
) -> dict[str, Any]:
    """Return the column values that move a page to another run at ``moved_at``.

    ``content`` replaces the page's, or is None to keep it. The run the page
    shows goes first in ``earlier_runs``, with its time in UTC and the
    household runs and charts its cards showed. The list is a new one:
    SQLAlchemy doesn't notice a change inside the stored one.
    """
    current = _current_run(publication)
    cards = version_cards(stored_content(publication.content))
    return {
        **run_values(run, published_at=moved_at),
        **({} if content is None else {"content": content_rows(content)}),
        "earlier_runs": [
            {
                "run_id": str(current.run_id),
                "published_at": current.published_at.astimezone(UTC).isoformat(),
                "cards": [
                    card.model_dump(mode="json", exclude_none=True) for card in cards
                ],
            },
            *publication.earlier_runs,
        ],
    }


def shown_runs(publication: PublishedReport) -> list[ShownRun]:
    """Return every run a page shows or has shown, newest first.

    An earlier run stored before cards could name a household has no
    ``cards``: its version showed none.
    """
    return [
        _current_run(publication),
        *(
            ShownRun(
                run_id=UUID(earlier["run_id"]),
                published_at=datetime.fromisoformat(earlier["published_at"]),
                cards=tuple(
                    VersionCard.model_validate(card)
                    for card in earlier.get("cards", [])
                ),
            )
            for earlier in publication.earlier_runs
        ),
    ]


def _block_in_version(
    block: MarkdownBlock | OutputBlock, cards: Mapping[CardIdentity, VersionCard]
) -> MarkdownBlock | OutputBlock | None:
    """Return the page's block as an earlier version shows it, or None if it doesn't.

    ``cards`` holds the version's own cards with a household or a chart.
    """
    if isinstance(block, MarkdownBlock) or not household_cards([block]):
        return block
    card = cards.get(card_identity(block))
    if card is None:
        return None
    household = block.household
    if household is not None:
        household = household.model_copy(update={"run_id": card.household_run_id})
    return block.model_copy(update={"household": household, "chart": card.chart})


def version_content(
    publication: PublishedReport, *, run_id: UUID
) -> list[MarkdownBlock | OutputBlock]:
    """Return the content of the page's version that shows the run ``run_id``.

    The newest version's is the page's content. An earlier version has the
    page's arrangement, texts and household names as they are now, with the
    household run and the chart that version showed in each card; a card
    with a household or a chart the version didn't show is left out.
    """
    content = stored_content(publication.content)
    current, *earlier_runs = shown_runs(publication)
    if run_id == current.run_id:
        return content
    cards = {
        card_identity(card): card
        for earlier in earlier_runs
        if earlier.run_id == run_id
        for card in earlier.cards
    }
    blocks = [_block_in_version(block, cards) for block in content]
    return [block for block in blocks if block is not None]


def publication_version_read(
    shown: ShownRun, versions_run: ReportRun | None
) -> PublicationVersionRead:
    """Return a version with the package versions its run ran on.

    ``versions_run`` is the report run that names them: the shown run itself,
    or a budget-window run's first year, None for one with no year.
    """
    return PublicationVersionRead(
        run_id=shown.run_id,
        country_package_version=(
            None if versions_run is None else versions_run.country_package_version
        ),
        policyengine_version=(
            None if versions_run is None else versions_run.policyengine_version
        ),
        published_at=shown.published_at,
    )


def publication_versions(
    shown: Sequence[ShownRun], runs: Mapping[UUID, ReportRun | None]
) -> list[PublicationVersionRead]:
    """Return a page's versions, newest first.

    ``runs`` holds the runs that still exist, by ID, each with the report run
    that names its package versions. The database keeps the run a page shows
    now, the first of ``shown``; an earlier one that is gone is left out.
    """
    current, *earlier_runs = shown
    return [
        publication_version_read(current, runs.get(current.run_id)),
        *(
            publication_version_read(earlier, runs[earlier.run_id])
            for earlier in earlier_runs
            if earlier.run_id in runs
        ),
    ]


def publication_read(
    publication: PublishedReport,
    *,
    country_id: str,
    versions: Sequence[PublicationVersionRead],
) -> PublicationRead:
    """Return the published report as its owner reads it, naming its card image."""
    return PublicationRead(
        user_report_id=publication.user_report_id,
        slug=publication.slug,
        country_id=country_id,
        summary=publication.summary,
        author_ids=list(publication.author_ids),
        tags=list(publication.tags),
        content=stored_content(publication.content),
        show_past_versions=publication.show_past_versions,
        versions=tuple(versions),
        published_at=_aware(publication.created_at),
        updated_at=_aware(publication.updated_at),
        image=page_image_summary(
            publication.image_media_type, publication.image_sha256
        ),
        image_credit=publication.image_credit,
        hide_header_image=publication.hide_header_image,
    )


def image_digest(data: bytes) -> str:
    """Return the SHA-256 of an image's bytes in lower-case hexadecimal."""
    return hashlib.sha256(data).hexdigest()


def _stored_media_type(media_type: str) -> PublishedImageMediaType:
    """Return a stored card image type, which the database holds to the three."""
    return _STORED_MEDIA_TYPE.validate_python(media_type)


def published_image_summary(stored: PublishedImageSummaryRow) -> PublishedImageSummary:
    """Return a card image's stored type and SHA-256 as the reads name it."""
    return PublishedImageSummary(
        media_type=_stored_media_type(stored.media_type), sha256=stored.sha256
    )


def page_image_summary(
    media_type: str | None, sha256: str | None
) -> PublishedImageSummary | None:
    """Return a page's card image as the reads name it, or None without one.

    The database holds a page to both columns or neither.
    """
    if media_type is None or sha256 is None:
        return None
    return published_image_summary(
        PublishedImageSummaryRow(media_type=media_type, sha256=sha256)
    )


def published_image_read(
    image: PublishedImageFile, *, updated_at: datetime
) -> PublishedImageRead:
    """Return the card image an author stored as their upload is answered."""
    return PublishedImageRead(
        media_type=image.media_type,
        sha256=image.sha256,
        size_bytes=len(image.data),
        updated_at=updated_at,
    )


def published_image_file(image: PublishedImageRow) -> PublishedImageFile:
    """Return a stored card image as anyone reads it."""
    return PublishedImageFile(
        media_type=_stored_media_type(image.media_type),
        sha256=image.sha256,
        data=image.data,
    )


def published_saved_report_read(
    shared: SharedUserReportRead,
) -> PublishedSavedReportRead:
    """Return the shared view's presentation fields a published report shows."""
    return PublishedSavedReportRead(
        source_note=shared.source_note,
        validation=shared.validation,
        budget_window_years=shared.budget_window_years,
        baseline_reform=shared.baseline_reform,
        archived=shared.archived,
    )


def published_report_read(
    page: PublicationRead,
    *,
    title: str | None,
    saved_report: PublishedSavedReportRead,
    shown: ShownVersions,
    report: StoredReportRead,
) -> PublishedReportRead:
    """Return the published report as anyone reads it.

    The content is the version read's. The report is labelled with the
    page's title, and shows none of the owner's notes.
    """
    return PublishedReportRead(
        id=page.user_report_id,
        slug=page.slug,
        country_id=page.country_id,
        title=title,
        summary=page.summary,
        author_ids=page.author_ids,
        tags=page.tags,
        content=shown.content,
        show_past_versions=page.show_past_versions,
        saved_report=saved_report,
        version=shown.version,
        versions=shown.readable,
        published_at=page.published_at,
        updated_at=page.updated_at,
        report=replace(report, label=title, description=None),
        image=page.image,
        image_credit=page.image_credit,
        hide_header_image=page.hide_header_image,
    )


def published_report_page(
    rows: Sequence[PublishedReportCardRow],
    *,
    country_id: str,
    offset: int,
    limit: int,
) -> PublishedReportPage:
    """Return a page of listing cards from up to ``limit + 1`` rows.

    A row beyond ``limit`` says that more follow; it isn't a card.
    """
    return PublishedReportPage(
        items=tuple(
            PublishedReportCardRead(
                id=row.user_report_id,
                slug=row.slug,
                country_id=country_id,
                title=row.title,
                summary=row.summary,
                author_ids=row.author_ids,
                tags=row.tags,
                report_data_last_modified=_aware(row.report_data_last_modified),
                image=page_image_summary(row.image_media_type, row.image_sha256),
            )
            for row in rows[:limit]
        ),
        offset=offset,
        limit=limit,
        has_more=len(rows) > limit,
    )
