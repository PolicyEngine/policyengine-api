"""The public listing of published reports, on SQLite's copy of the schema.

Anyone lists a country's published reports as the research page's cards:
each card's title (the saved report's name), summary, authors, tags, the
date its report data last changed (when the page last moved to a newer
run) and its card image's type and SHA-256. The newest report data comes
first. A card names nothing of the owner's. With a slug, the listing holds
the country's one page that has, or had, that address.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import update
from sqlmodel import col

from policyengine_api.data.v2.models import PublishedReport
from policyengine_api.services.v2.published_reports.types import (
    PublicationCreateInput,
    PublicationUpdateInput,
    PublicationVersionInput,
    PublishedImageSummary,
    PublishedImageUpload,
    PublishedReportCardRead,
)
from tests.fixtures.database_sessions import sqlite_v2_sessions
from tests.unit.v2.published_report_support import (
    publication_body,
    published_report_service,
    store_report_run,
    store_saved_report,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from uuid import UUID

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.unit.v2.published_report_support import SavedReportRows

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
FIRST_DATA_CHANGE = datetime(2026, 11, 1, 9, tzinfo=UTC)


@pytest.fixture
def sessions() -> Iterator[sessionmaker[Session]]:
    with sqlite_v2_sessions() as session_factory:
        yield session_factory


def _publish(
    sessions: sessionmaker[Session],
    *,
    name: str = "Expanded child tax credit",
    country_id: str = "us",
    days_later: int = 0,
    slug: str | None = None,
) -> SavedReportRows:
    """Publish a new saved report whose report data changed ``days_later``."""
    chosen_slug = {} if slug is None else {"slug": slug}
    with sessions.begin() as session:
        saved = store_saved_report(session, name=name, country_id=country_id)
        assert saved.report_id is not None
        run_id = store_report_run(session, saved.report_id)
    published_report_service(sessions).publish_report(
        principal=saved.principal,
        country_id=country_id,
        user_report_id=saved.user_report_id,
        publication_input=PublicationCreateInput.model_validate(
            publication_body(run_id, **chosen_slug)
        ),
    )
    _set_report_data_date(sessions, saved.user_report_id, days_later=days_later)
    return saved


def _set_report_data_date(
    sessions: sessionmaker[Session], user_report_id: UUID, *, days_later: int
) -> None:
    """Date the page's move to its run ``days_later`` after the first change."""
    with sessions.begin() as session:
        session.execute(
            update(PublishedReport)
            .where(col(PublishedReport.user_report_id) == user_report_id)
            .values(run_published_at=FIRST_DATA_CHANGE + timedelta(days=days_later))
        )


def _list(sessions: sessionmaker[Session], **page: int):
    return published_report_service(sessions).list_published_reports(
        country_id="us", offset=page.get("offset", 0), limit=page.get("limit", 100)
    )


def _found(
    sessions: sessionmaker[Session], slug: str, *, country_id: str = "us"
) -> list[tuple[UUID, str]]:
    """Return the ID and current slug of each card the listing finds at ``slug``."""
    listing = published_report_service(sessions).list_published_reports(
        country_id=country_id, slug=slug, offset=0, limit=100
    )
    assert listing.has_more is False
    return [(card.id, card.slug) for card in listing.items]


def test_anyone_lists_a_published_report_as_its_card(sessions) -> None:
    saved = _publish(sessions, slug="child-tax-credit")

    listing = _list(sessions)

    assert listing.items == (
        PublishedReportCardRead(
            id=saved.user_report_id,
            slug="child-tax-credit",
            country_id="us",
            title="Expanded child tax credit",
            summary="What a larger child tax credit costs and who gains.",
            author_ids=["nikhil-woodruff"],
            tags=["us", "child-tax-credit"],
            report_data_last_modified=FIRST_DATA_CHANGE,
            image=None,
        ),
    )
    assert (listing.offset, listing.limit, listing.has_more) == (0, 100, False)


def test_a_card_names_nothing_of_the_owner(sessions) -> None:
    fields = {field.name for field in dataclasses.fields(PublishedReportCardRead)}

    assert fields == {
        "id",
        "slug",
        "country_id",
        "title",
        "summary",
        "author_ids",
        "tags",
        "report_data_last_modified",
        "image",
    }


def test_the_newest_report_data_comes_first(sessions) -> None:
    older = _publish(sessions, name="Older", days_later=1)
    newer = _publish(sessions, name="Newer", days_later=2)
    moved = _publish(sessions, name="Moved", days_later=0)
    with sessions.begin() as session:
        assert moved.report_id is not None
        newest_run_id = store_report_run(session, moved.report_id, days_later=3)
    published_report_service(sessions).add_publication_version(
        principal=moved.principal,
        country_id="us",
        user_report_id=moved.user_report_id,
        version_input=PublicationVersionInput(run_id=newest_run_id),
    )
    _set_report_data_date(sessions, moved.user_report_id, days_later=3)

    listing = _list(sessions)

    assert [card.id for card in listing.items] == [
        moved.user_report_id,
        newer.user_report_id,
        older.user_report_id,
    ]
    assert listing.items[0].report_data_last_modified == FIRST_DATA_CHANGE + (
        timedelta(days=3)
    )


def test_editing_the_page_or_its_image_leaves_its_report_data_date(sessions) -> None:
    saved = _publish(sessions)
    service = published_report_service(sessions)

    service.update_publication(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
        publication_input=PublicationUpdateInput(summary="A shorter summary."),
    )
    uploaded = service.put_publication_image(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
        image=PublishedImageUpload(declared_media_type="image/png", data=PNG_BYTES),
    )

    (card,) = _list(sessions).items
    assert card.summary == "A shorter summary."
    assert card.report_data_last_modified == FIRST_DATA_CHANGE
    assert card.image == PublishedImageSummary(
        media_type="image/png", sha256=uploaded.sha256
    )


def test_only_the_countrys_published_pages_are_listed(sessions) -> None:
    listed = _publish(sessions)
    _publish(sessions, country_id="uk")
    withdrawn = _publish(sessions)
    with sessions.begin() as session:
        store_saved_report(session, name="Never published")
    published_report_service(sessions).withdraw_publication(
        principal=withdrawn.principal,
        country_id="us",
        user_report_id=withdrawn.user_report_id,
    )

    assert [card.id for card in _list(sessions).items] == [listed.user_report_id]


def test_the_listing_is_read_a_page_at_a_time(sessions) -> None:
    saved_reports = [_publish(sessions, days_later=day) for day in range(5)]
    newest_first = [saved.user_report_id for saved in reversed(saved_reports)]

    first = _list(sessions, offset=0, limit=2)
    middle = _list(sessions, offset=2, limit=2)
    last = _list(sessions, offset=4, limit=2)
    beyond = _list(sessions, offset=5, limit=2)

    assert [card.id for card in first.items] == newest_first[:2]
    assert [card.id for card in middle.items] == newest_first[2:4]
    assert [card.id for card in last.items] == newest_first[4:]
    assert (first.has_more, middle.has_more, last.has_more) == (True, True, False)
    assert (beyond.items, beyond.has_more) == ((), False)
    assert (middle.offset, middle.limit) == (2, 2)


def test_pages_with_the_same_report_data_date_keep_one_order(sessions) -> None:
    saved_reports = [_publish(sessions, days_later=0) for _page in range(3)]

    first = _list(sessions, offset=0, limit=2)
    rest = _list(sessions, offset=2, limit=2)

    listed = [card.id for card in (*first.items, *rest.items)]
    assert sorted(listed) == sorted(saved.user_report_id for saved in saved_reports)
    assert len(set(listed)) == 3


def test_a_slug_finds_the_one_page_that_has_or_had_it(sessions) -> None:
    renamed = _publish(sessions, slug="child-tax-credit")
    other = _publish(sessions, slug="child-tax-credit-2026", days_later=1)
    published_report_service(sessions).update_publication(
        principal=renamed.principal,
        country_id="us",
        user_report_id=renamed.user_report_id,
        publication_input=PublicationUpdateInput.model_validate({"slug": "ctc"}),
    )

    assert _found(sessions, "ctc") == [(renamed.user_report_id, "ctc")]
    assert _found(sessions, "child-tax-credit") == [(renamed.user_report_id, "ctc")]
    assert _found(sessions, "child-tax-credit-2026") == [
        (other.user_report_id, "child-tax-credit-2026")
    ]
    assert len(_list(sessions).items) == 2


def test_an_unknown_slug_or_another_countrys_finds_nothing(sessions) -> None:
    british = _publish(sessions, slug="two-child-limit", country_id="uk")
    _publish(sessions, slug="child-tax-credit")

    assert _found(sessions, "flat-tax") == []
    assert _found(sessions, "child-tax") == []
    assert _found(sessions, "two-child-limit") == []
    assert _found(sessions, "two-child-limit", country_id="uk") == [
        (british.user_report_id, "two-child-limit")
    ]


def test_a_current_slug_is_found_before_another_pages_earlier_one(sessions) -> None:
    """Code keeps one slug to one page; if two ever hold it, the current one wins."""
    earlier = _publish(sessions, slug="flat-tax", days_later=1)
    current = _publish(sessions, slug="child-tax-credit")
    with sessions.begin() as session:
        session.execute(
            update(PublishedReport)
            .where(col(PublishedReport.user_report_id) == earlier.user_report_id)
            .values(earlier_slugs=["child-tax-credit"])
        )

    assert _found(sessions, "child-tax-credit") == [
        (current.user_report_id, "child-tax-credit")
    ]
