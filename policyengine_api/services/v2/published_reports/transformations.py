"""Conversions between published-report rows, inputs and reads."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from pydantic import TypeAdapter

from policyengine_api.data.v2.models.published_reports import (
    PublishedImageMediaType,
)
from policyengine_api.services.v2.published_reports.types import (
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
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from uuid import UUID

    from policyengine_api.data.v2.models import (
        PublishedReport,
        PublishedReportImage,
        PublishedReportVersion,
        ReportRun,
    )
    from policyengine_api.data.v2.models.reports import ReportType
    from policyengine_api.services.v2.published_reports.types import (
        PublicationFields,
        PublicationUpdateInput,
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


def _aware(moment: datetime) -> datetime:
    """Return a stored time in UTC; SQLite returns it without its zone."""
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def publication_values(fields: PublicationFields) -> dict[str, Any]:
    """Return a published report's column values from an author's fields."""
    return {
        "summary": fields.summary,
        "author_ids": list(fields.author_ids),
        "tags": list(fields.tags),
        "content": [block.model_dump() for block in fields.content],
        "show_past_versions": fields.show_past_versions,
    }


def publication_update_values(edit: PublicationUpdateInput) -> dict[str, Any]:
    """Return the column values an edit sets: the fields it sends."""
    values = edit.model_dump(include=edit.model_fields_set)
    if "content" in values:
        values["content"] = [block.model_dump() for block in edit.content or []]
    return values


def published_run(report_type: ReportType, run_id: UUID) -> PublishedRun:
    """Return the run a version shows: a budget window's is a budget-window run."""
    if report_type == "budget_window":
        return PublishedRun(budget_window_run_id=run_id)
    return PublishedRun(report_run_id=run_id)


def publication_version_read(
    version: PublishedReportVersion,
    report_run: ReportRun | None,
    window_first_years: Mapping[UUID, ReportRun],
) -> PublicationVersionRead:
    """Return a version with its run's versions.

    A report run's are its own; a budget-window run's are its first year's,
    or none for a window run with no year.
    """
    run_id = version.report_run_id or version.budget_window_run_id
    if run_id is None:
        msg = f"Published report version {version.id} names no run"
        raise ValueError(msg)
    versions_run = (
        report_run
        if version.budget_window_run_id is None
        else window_first_years.get(version.budget_window_run_id)
    )
    return PublicationVersionRead(
        id=version.id,
        run_id=run_id,
        country_package_version=(
            None if versions_run is None else versions_run.country_package_version
        ),
        policyengine_version=(
            None if versions_run is None else versions_run.policyengine_version
        ),
        published_at=_aware(version.created_at),
    )


def publication_read(
    publication: PublishedReport,
    *,
    country_id: str,
    versions: Sequence[PublicationVersionRead],
    image: PublishedImageSummary | None,
) -> PublicationRead:
    """Return the published report as its owner reads it, naming its card image."""
    return PublicationRead(
        user_report_id=publication.user_report_id,
        country_id=country_id,
        summary=publication.summary,
        author_ids=list(publication.author_ids),
        tags=list(publication.tags),
        content=stored_content(publication.content),
        show_past_versions=publication.show_past_versions,
        versions=tuple(versions),
        published_at=_aware(publication.created_at),
        updated_at=_aware(publication.updated_at),
        image=image,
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
    stored: PublishedImageSummaryRow | None,
) -> PublishedImageSummary | None:
    """Return a page's card image as the reads name it, or None without one."""
    return None if stored is None else published_image_summary(stored)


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


def published_image_file(image: PublishedReportImage) -> PublishedImageFile:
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
        provisions=shared.provisions,
        validation=shared.validation,
        budget_window_years=shared.budget_window_years,
        baseline_reform=shared.baseline_reform,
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

    The report is labelled with the page's title, and shows none of the
    owner's notes.
    """
    return PublishedReportRead(
        id=page.user_report_id,
        country_id=page.country_id,
        title=title,
        summary=page.summary,
        author_ids=page.author_ids,
        tags=page.tags,
        content=page.content,
        show_past_versions=page.show_past_versions,
        saved_report=saved_report,
        version=shown.version,
        versions=shown.readable,
        published_at=page.published_at,
        updated_at=page.updated_at,
        report=replace(report, label=title, description=None),
        image=page.image,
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
                country_id=country_id,
                title=row.title,
                summary=row.summary,
                author_ids=row.author_ids,
                tags=row.tags,
                report_data_last_modified=_aware(row.report_data_last_modified),
                image=page_image_summary(
                    None
                    if row.image_media_type is None or row.image_sha256 is None
                    else PublishedImageSummaryRow(
                        media_type=row.image_media_type, sha256=row.image_sha256
                    )
                ),
            )
            for row in rows[:limit]
        ),
        offset=offset,
        limit=limit,
        has_more=len(rows) > limit,
    )
