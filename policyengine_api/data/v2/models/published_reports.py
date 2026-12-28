"""Canonical SQLModel table for saved reports published as public pages.

An author or admin publishes one of their saved reports as a public,
read-only page, linked by the saved report's ID and found by the slug its
author chose. The page has its own summary, authors, tags and content, and
shows one succeeded run of the report: each run it has shown is a version,
and the newest is the one it shows. A page may have a card image, which the
research page's listing shows, with a credit, and its author may show the
image only on that card. One row holds all of it. API v1 writes the table;
nothing else reads it.
"""

from datetime import datetime
from typing import Any, Literal, get_args
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlmodel import Field, SQLModel

from policyengine_api.data.v2.models.base import sha256_digest_check, utc_now

# The longest slug, the last part of a page's address, a page may have.
MAXIMUM_PUBLISHED_SLUG_LENGTH = 100
# The longest card summary a page may have.
MAXIMUM_PUBLISHED_SUMMARY_LENGTH = 300
# The largest card image a page may have, in bytes: 1 MiB.
MAXIMUM_PUBLISHED_IMAGE_BYTES = 1024 * 1024
# The longest credit a page's card image may have: one line of plain text.
MAXIMUM_PUBLISHED_IMAGE_CREDIT_LENGTH = 300
# The card image's media types. SVG is never one: it can carry scripts.
PublishedImageMediaType = Literal["image/png", "image/jpeg", "image/webp"]
PUBLISHED_IMAGE_MEDIA_TYPES: tuple[PublishedImageMediaType, ...] = get_args(
    PublishedImageMediaType
)


def _jsonb_type() -> sa.types.TypeEngine[Any]:
    # Typed JSON storage is one of the reviewed direct-SQLAlchemy exceptions.
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


class PublishedReport(SQLModel, table=True):
    """A saved report published as a public page, keyed by the saved report's ID.

    ``report_id`` is the report the saved report names, and the composite
    foreign key ``(user_report_id, report_id)`` to
    ``user_report_associations (id, report_id)`` holds it to that: deleting
    the saved report, or its owner's account, deletes the page, and the
    database refuses to repoint a published saved report to another report.
    ``summary``, ``author_ids`` (IDs from the website's ``authors.json``),
    ``tags`` (the website's topic and location tags) and ``content`` (an
    ordered list of Markdown and output-card blocks; a card left out is
    removed) are the page's own; its arrangement and texts serve every
    version. A card may name a household of the saved report (its household
    report, a run of that report, and what the page calls it) and a chart of
    that run (its variable and the extra calculations it draws). Those are
    the newest version's, and the publishing service checks their IDs, which
    no foreign key holds. ``show_past_versions`` says whether readers may
    open earlier versions.

    ``slug`` is the last part of the page's address, which no other page has,
    and ``earlier_slugs`` the ones it had before, newest first. The database
    doesn't compare those with other pages' slugs; the publishing service
    does.

    The page shows one run of its report: the report run ``report_run_id``
    of an economy or household report, or the budget-window run
    ``budget_window_run_id`` of a budget window. It moved to that run at
    ``run_published_at``, and the run can't be deleted. ``earlier_runs``
    lists the runs it showed before, newest first, each as ``run_id``;
    ``published_at``, when the page moved to it; and ``cards``, the
    household run and the chart each card with either then showed, as
    ``output``, ``household_report_id``, ``household_run_id`` and ``chart``,
    each left out when there is none. An entry stored before cards could name
    a household has no ``cards``. The database doesn't keep those runs.

    ``image_data`` is the bytes of the page's card image, which the research
    page's listing shows, at most 1 MiB; ``image_media_type`` is
    ``image/png``, ``image/jpeg`` or ``image/webp``; and ``image_sha256`` is
    the SHA-256 of the bytes in lower-case hexadecimal, which the image's
    reads name and its response gives as its ETag. All three are null for a
    page with no card image.

    ``image_credit`` credits the card image: one line of plain text, at most
    300 characters, or null for none. The page shows it only while it has a
    card image, and it stays when the image is removed. ``hide_header_image``
    shows the card image only on the research page's card, not at the top of
    the page; it is false unless the author sets it, and the database gives
    false to every page stored before the column was added.
    """

    __tablename__ = "published_reports"
    __table_args__ = (
        # The foreign keys are named here: the naming convention's names are
        # longer than PostgreSQL's 63-character limit.
        sa.ForeignKeyConstraint(
            ["user_report_id", "report_id"],
            ["user_report_associations.id", "user_report_associations.report_id"],
            name="fk_published_reports_user_report_report",
            ondelete="CASCADE",
            onupdate="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["report_run_id", "report_id"],
            ["report_runs.id", "report_runs.report_id"],
            name="fk_published_reports_report_run",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["budget_window_run_id", "report_id"],
            ["budget_window_runs.id", "budget_window_runs.report_id"],
            name="fk_published_reports_budget_window_run",
            ondelete="RESTRICT",
        ),
        # Both written without <> or = between conditions, as
        # HouseholdJob's one-source check is, and for its reason: reflected,
        # those lose their first and last parenthesis and don't parse.
        sa.CheckConstraint(
            "(report_run_id IS NOT NULL AND budget_window_run_id IS NULL) "
            "OR (report_run_id IS NULL AND budget_window_run_id IS NOT NULL)",
            name="ck_published_reports_one_run",
        ),
        sa.CheckConstraint(
            "(image_media_type IS NOT NULL AND image_sha256 IS NOT NULL "
            "AND image_data IS NOT NULL) "
            "OR (image_media_type IS NULL AND image_sha256 IS NULL "
            "AND image_data IS NULL)",
            name="ck_published_reports_image_whole",
        ),
        sa.CheckConstraint(
            "image_media_type IN ("
            + ", ".join(f"'{media_type}'" for media_type in PUBLISHED_IMAGE_MEDIA_TYPES)
            + ")",
            name="ck_published_reports_image_media_type",
        ),
        sha256_digest_check("image_sha256", "ck_published_reports_image_sha256"),
        # length() counts a bytea's or a BLOB's bytes, in PostgreSQL and SQLite.
        sa.CheckConstraint(
            f"length(image_data) <= {MAXIMUM_PUBLISHED_IMAGE_BYTES}",
            name="ck_published_reports_image_size",
        ),
    )

    user_report_id: UUID = Field(primary_key=True)
    report_id: UUID
    slug: str = Field(max_length=MAXIMUM_PUBLISHED_SLUG_LENGTH, unique=True)
    earlier_slugs: list[str] = Field(default_factory=list, sa_type=_jsonb_type())
    report_run_id: UUID | None = Field(default=None, index=True)
    budget_window_run_id: UUID | None = Field(default=None, index=True)
    run_published_at: datetime = Field(sa_type=sa.DateTime(timezone=True))
    earlier_runs: list[dict[str, Any]] = Field(
        default_factory=list, sa_type=_jsonb_type()
    )
    summary: str = Field(max_length=MAXIMUM_PUBLISHED_SUMMARY_LENGTH)
    author_ids: list[str] = Field(sa_type=_jsonb_type())
    tags: list[str] = Field(sa_type=_jsonb_type())
    content: list[dict[str, Any]] = Field(sa_type=_jsonb_type())
    show_past_versions: bool = Field(
        default=False, sa_column_kwargs={"server_default": sa.false()}
    )
    image_media_type: str | None = Field(default=None, max_length=16)
    image_sha256: str | None = Field(default=None, max_length=64)
    image_data: bytes | None = Field(default=None, sa_type=sa.LargeBinary)
    image_credit: str | None = Field(
        default=None, max_length=MAXIMUM_PUBLISHED_IMAGE_CREDIT_LENGTH
    )
    hide_header_image: bool = Field(
        default=False, sa_column_kwargs={"server_default": sa.false()}
    )
    # Kept as the base models declare them, without the base's ``id``: the
    # saved report's ID is this row's.
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_type=sa.DateTime(timezone=True),
        sa_column_kwargs={"server_default": sa.func.now()},
    )
    updated_at: datetime = Field(
        default_factory=utc_now,
        sa_type=sa.DateTime(timezone=True),
        sa_column_kwargs={"server_default": sa.func.now(), "onupdate": sa.func.now()},
    )
