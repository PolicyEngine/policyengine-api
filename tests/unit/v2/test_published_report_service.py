"""Publishing a saved report, and reading it publicly, on SQLite's copy of the schema.

An author publishes one of their saved reports, showing one succeeded run of
its report; the page has a summary, authors, tags and content of its own,
and moves to newer runs as versions. Anyone reads the published page by the
saved report's ID, with the run of its newest version, or of an earlier one
when the author shows past versions.

The author chooses the page's slug, the last part of its address, and may
change it: an earlier slug still finds the page, and no other page may take
it. Each card keeps the width, caption and side text its author gave it.
The page's picture keeps its credit, which an edit removes with null, and
the author's choice to show it only on the research page's card.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from sqlalchemy import delete, update
from sqlmodel import col

from policyengine_api.data.v2.models import (
    BudgetWindowRun,
    PublishedReport,
    ReportRun,
    ReportRunStatus,
    User,
)
from policyengine_api.services.v2.associations.validators import (
    AssociationConflictError,
)
from policyengine_api.services.v2.identity.types import UnauthenticatedPrincipal
from policyengine_api.services.v2.published_reports.types import (
    OutputBlock,
    PublicationCreateInput,
    PublicationUpdateInput,
    PublicationVersionInput,
)
from policyengine_api.services.v2.published_reports.validators import (
    PublicationExistsError,
    PublicationNotFoundError,
    PublicationRunAlreadyShownError,
    PublicationRunNotFoundError,
    PublicationRunNotSucceededError,
    PublishedReportNotFoundError,
    PublishedVersionNotFoundError,
    UnpublishableUserReportError,
)
from policyengine_api.services.v2.user_reports.database_session import (
    UserReportDatabaseSession,
)
from policyengine_api.services.v2.user_reports.services import V2UserReportService
from policyengine_api.services.v2.user_reports.types import UserReportUpdateInput
from policyengine_api.services.v2.user_reports.validators import (
    PublishedUserReportNameRequiredError,
    PublishedUserReportRepointError,
    UserReportNotFoundError,
)
from tests.fixtures.database_sessions import sqlite_v2_sessions
from tests.unit.v2.published_report_support import (
    RecordingReportReader,
    author_principal,
    output_block,
    publication_body,
    published_report_service,
    store_budget_window_run,
    store_report,
    store_report_run,
    store_saved_report,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from uuid import UUID

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from policyengine_api.services.v2.published_reports.services import (
        V2PublishedReportService,
    )
    from policyengine_api.services.v2.published_reports.types import PublicationRead
    from tests.unit.v2.published_report_support import SavedReportRows


@pytest.fixture
def sessions() -> Iterator[sessionmaker[Session]]:
    with sqlite_v2_sessions() as session_factory:
        yield session_factory


def _publish(
    service: V2PublishedReportService,
    saved: SavedReportRows,
    run_id: UUID,
    **changes: object,
) -> PublicationRead:
    return service.publish_report(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
        publication_input=PublicationCreateInput.model_validate(
            publication_body(run_id, **changes)
        ),
    )


def _saved_report_with_run(
    sessions: sessionmaker[Session], **saved_report_columns: object
) -> tuple[SavedReportRows, UUID]:
    with sessions.begin() as session:
        saved = store_saved_report(session, **saved_report_columns)
        assert saved.report_id is not None
        run_id = store_report_run(session, saved.report_id)
    return saved, run_id


def _add_newer_run(
    sessions: sessionmaker[Session],
    saved: SavedReportRows,
    *,
    status: ReportRunStatus = ReportRunStatus.SUCCEEDED,
    days_later: int = 1,
) -> UUID:
    assert saved.report_id is not None
    with sessions.begin() as session:
        return store_report_run(
            session, saved.report_id, status=status, days_later=days_later
        )


def _move(
    service: V2PublishedReportService, saved: SavedReportRows, run_id: UUID
) -> PublicationRead:
    return service.add_publication_version(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
        version_input=PublicationVersionInput(run_id=run_id),
    )


def _edit(
    service: V2PublishedReportService, saved: SavedReportRows, **fields: object
) -> PublicationRead:
    return service.update_publication(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
        publication_input=PublicationUpdateInput.model_validate(fields),
    )


def _page_at(
    service: V2PublishedReportService, slug: str, *, country_id: str = "us"
) -> list[tuple[UUID, str]]:
    """Return the ID and current slug of each page the listing finds at ``slug``."""
    listing = service.list_published_reports(
        country_id=country_id, slug=slug, offset=0, limit=100
    )
    return [(card.id, card.slug) for card in listing.items]


def _page_published_at(
    sessions: sessionmaker[Session], slug: str, *, then: str | None = None
) -> SavedReportRows:
    """Publish a new saved report at ``slug``, and change that to ``then``."""
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    _publish(service, saved, run_id, slug=slug)
    if then is not None:
        _edit(service, saved, slug=then)
    return saved


def test_an_author_publishes_a_succeeded_run_of_their_saved_report(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)

    publication = _publish(service, saved, run_id)

    assert publication.user_report_id == saved.user_report_id
    assert publication.country_id == "us"
    assert publication.summary == "What a larger child tax credit costs and who gains."
    assert publication.author_ids == ["nikhil-woodruff"]
    assert publication.tags == ["us", "child-tax-credit"]
    assert [block.model_dump() for block in publication.content] == [
        {"type": "markdown", "markdown": "## Why this reform"},
        output_block("budgetary_impact"),
        output_block("poverty_impact"),
    ]
    assert publication.show_past_versions is False
    assert [
        (version.run_id, version.country_package_version, version.policyengine_version)
        for version in publication.versions
    ] == [(run_id, "1.5.0", "4.2.0")]
    assert publication.versions[0].published_at == publication.published_at
    assert (
        service.get_publication(
            principal=saved.principal,
            country_id="us",
            user_report_id=saved.user_report_id,
        )
        == publication
    )


def test_a_page_is_published_at_the_slug_its_author_chose(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)

    published = _publish(service, saved, run_id, slug="child-tax-credit")

    owner_read = service.get_publication(
        principal=saved.principal, country_id="us", user_report_id=saved.user_report_id
    )
    public_read = service.get_published_report(
        country_id="us", user_report_id=saved.user_report_id
    )
    assert (published.slug, owner_read.slug, public_read.slug) == (
        "child-tax-credit",
        "child-tax-credit",
        "child-tax-credit",
    )
    assert _page_at(service, "child-tax-credit") == [
        (saved.user_report_id, "child-tax-credit")
    ]


def test_an_earlier_slug_still_finds_the_page_with_its_current_one(sessions) -> None:
    saved = _page_published_at(sessions, "child-tax-credit")
    service = published_report_service(sessions)

    edited = _edit(service, saved, slug="larger-child-tax-credit")
    edited_again = _edit(service, saved, slug="ctc-2026")

    assert edited.slug == "larger-child-tax-credit"
    assert edited_again.slug == "ctc-2026"
    for slug in ("child-tax-credit", "larger-child-tax-credit", "ctc-2026"):
        assert _page_at(service, slug) == [(saved.user_report_id, "ctc-2026")], slug
    with sessions() as session:
        page = session.get(PublishedReport, saved.user_report_id)
        assert page is not None
        assert page.earlier_slugs == ["larger-child-tax-credit", "child-tax-credit"]


def test_an_author_goes_back_to_an_earlier_slug(sessions) -> None:
    saved = _page_published_at(sessions, "child-tax-credit", then="ctc-2026")
    service = published_report_service(sessions)

    returned = _edit(service, saved, slug="child-tax-credit")

    assert returned.slug == "child-tax-credit"
    for slug in ("child-tax-credit", "ctc-2026"):
        assert _page_at(service, slug) == [(saved.user_report_id, "child-tax-credit")]
    with sessions() as session:
        page = session.get(PublishedReport, saved.user_report_id)
        assert page is not None
        assert page.earlier_slugs == ["ctc-2026"]


@pytest.mark.parametrize("taken", ["child-tax-credit", "ctc-2026"])
def test_a_slug_another_page_has_or_had_is_refused(sessions, taken: str) -> None:
    other = _page_published_at(sessions, "child-tax-credit", then="ctc-2026")
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    refusal = f"Another published report has the slug {taken}"

    with pytest.raises(AssociationConflictError, match=refusal):
        _publish(service, saved, run_id, slug=taken)
    _publish(service, saved, run_id, slug="flat-tax")
    with pytest.raises(AssociationConflictError, match=refusal):
        _edit(service, saved, slug=taken, summary="Not stored either.")

    unchanged = service.get_publication(
        principal=saved.principal, country_id="us", user_report_id=saved.user_report_id
    )
    assert unchanged.slug == "flat-tax"
    assert unchanged.summary != "Not stored either."
    assert _page_at(service, taken) == [(other.user_report_id, "ctc-2026")]


def test_a_slug_of_the_other_countrys_page_is_refused(sessions) -> None:
    """One address belongs to one page, whichever country's it is."""
    _page_published_at(sessions, "child-tax-credit")
    saved, run_id = _saved_report_with_run(sessions, country_id="uk")

    with pytest.raises(AssociationConflictError, match="child-tax-credit"):
        published_report_service(sessions).publish_report(
            principal=saved.principal,
            country_id="uk",
            user_report_id=saved.user_report_id,
            publication_input=PublicationCreateInput.model_validate(
                publication_body(run_id, slug="child-tax-credit")
            ),
        )


@pytest.mark.parametrize("part", ["child-tax-credit", "tax-credit-2026", "tax", "c"])
def test_a_slug_that_is_only_part_of_another_pages_earlier_one_is_free(
    sessions, part: str
) -> None:
    other = _page_published_at(
        sessions, "child-tax-credit-2026", then="larger-credit-for-children"
    )
    service = published_report_service(sessions)
    assert _page_at(service, part) == []

    saved = _page_published_at(sessions, part)

    assert _page_at(service, part) == [(saved.user_report_id, part)]
    assert _page_at(service, "child-tax-credit-2026") == [
        (other.user_report_id, "larger-credit-for-children")
    ]


@pytest.mark.parametrize(
    "fields", [{"summary": "A shorter summary."}, {"slug": "child-tax-credit"}]
)
def test_an_edit_without_another_slug_leaves_the_slug(sessions, fields) -> None:
    saved = _page_published_at(sessions, "child-tax-credit")

    edited = _edit(published_report_service(sessions), saved, **fields)

    assert edited.slug == "child-tax-credit"
    with sessions() as session:
        page = session.get(PublishedReport, saved.user_report_id)
        assert page is not None
        assert page.earlier_slugs == []


def test_withdrawing_a_page_frees_its_slugs(sessions) -> None:
    withdrawn = _page_published_at(sessions, "child-tax-credit", then="ctc-2026")
    service = published_report_service(sessions)
    service.withdraw_publication(
        principal=withdrawn.principal,
        country_id="us",
        user_report_id=withdrawn.user_report_id,
    )

    for slug in ("child-tax-credit", "ctc-2026"):
        assert _page_at(service, slug) == []
        saved = _page_published_at(sessions, slug)
        assert _page_at(service, slug) == [(saved.user_report_id, slug)]


def test_each_card_keeps_its_width_caption_and_side_text(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    poverty = output_block(
        "poverty_impact",
        width="half",
        side_text="Child poverty falls most.",
        caption="Source: PolicyEngine, 2026.",
    )
    content = [
        {"type": "markdown", "markdown": "## Why this reform"},
        poverty,
        {"type": "output", "output": "budgetary_impact"},
    ]

    published = _publish(service, saved, run_id, content=content)
    edited = _edit(service, saved, content=[content[2], {**poverty, "caption": None}])

    assert [block.model_dump() for block in published.content] == [
        content[0],
        poverty,
        output_block("budgetary_impact"),
    ]
    expected_after_edit = [
        output_block("budgetary_impact"),
        {**poverty, "caption": None},
    ]
    public_read = service.get_published_report(
        country_id="us", user_report_id=saved.user_report_id
    )
    for page in (edited, public_read):
        assert [block.model_dump() for block in page.content] == expected_after_edit


def test_a_card_stored_without_a_layout_reads_at_full_width(sessions) -> None:
    saved = _page_published_at(sessions, "child-tax-credit")
    with sessions.begin() as session:
        session.execute(
            update(PublishedReport)
            .where(col(PublishedReport.user_report_id) == saved.user_report_id)
            .values(content=[{"type": "output", "output": "budgetary_impact"}])
        )

    page = published_report_service(sessions).get_published_report(
        country_id="us", user_report_id=saved.user_report_id
    )

    assert [block.model_dump() for block in page.content] == [
        output_block("budgetary_impact")
    ]


def test_a_budget_window_is_published_with_its_budget_window_run(sessions) -> None:
    with sessions.begin() as session:
        report_id = store_report(session, budget_window_size=10)
        saved = store_saved_report(session, report_id=report_id)
        window_run_id = store_budget_window_run(session, report_id)
    service = published_report_service(sessions)

    publication = _publish(service, saved, window_run_id)

    assert [version.run_id for version in publication.versions] == [window_run_id]
    assert publication.versions[0].policyengine_version == "4.2.0"


def test_a_budget_windows_year_is_not_one_of_its_runs_to_publish(sessions) -> None:
    with sessions.begin() as session:
        report_id = store_report(session, budget_window_size=10)
        saved = store_saved_report(session, report_id=report_id)
        window_run_id = store_budget_window_run(session, report_id)
        year_run_id = store_report_run(
            session, report_id, budget_window_run_id=window_run_id, days_later=1
        )

    with pytest.raises(PublicationRunNotFoundError):
        _publish(published_report_service(sessions), saved, year_run_id)


def test_a_run_of_another_report_is_refused(sessions) -> None:
    saved, _run_id = _saved_report_with_run(sessions)
    with sessions.begin() as session:
        other_run_id = store_report_run(session, store_report(session))

    with pytest.raises(PublicationRunNotFoundError):
        _publish(published_report_service(sessions), saved, other_run_id)


@pytest.mark.parametrize(
    "status",
    [ReportRunStatus.PENDING, ReportRunStatus.RUNNING, ReportRunStatus.FAILED],
)
def test_a_run_that_has_not_succeeded_is_refused(sessions, status) -> None:
    with sessions.begin() as session:
        saved = store_saved_report(session)
        assert saved.report_id is not None
        run_id = store_report_run(session, saved.report_id, status=status)

    with pytest.raises(PublicationRunNotSucceededError):
        _publish(published_report_service(sessions), saved, run_id)


def test_a_saved_report_naming_only_a_v1_report_cannot_be_published(sessions) -> None:
    with sessions.begin() as session:
        saved = store_saved_report(session, legacy_report_id=615)

    with pytest.raises(UnpublishableUserReportError, match="v1 report"):
        _publish(published_report_service(sessions), saved, uuid4())


@pytest.mark.parametrize("name", [None, "", "   "])
def test_a_saved_report_without_a_name_cannot_be_published(sessions, name) -> None:
    saved, run_id = _saved_report_with_run(sessions, name=name)

    with pytest.raises(UnpublishableUserReportError, match="name"):
        _publish(published_report_service(sessions), saved, run_id)


def test_another_users_saved_report_is_not_found(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)

    with pytest.raises(UserReportNotFoundError):
        service.publish_report(
            principal=author_principal(),
            country_id="us",
            user_report_id=saved.user_report_id,
            publication_input=PublicationCreateInput.model_validate(
                publication_body(run_id)
            ),
        )
    with pytest.raises(UserReportNotFoundError):
        service.publish_report(
            principal=saved.principal,
            country_id="uk",
            user_report_id=saved.user_report_id,
            publication_input=PublicationCreateInput.model_validate(
                publication_body(run_id)
            ),
        )


def test_a_saved_report_is_published_once(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    _publish(service, saved, run_id)

    with pytest.raises(PublicationExistsError):
        _publish(service, saved, run_id)


def test_the_author_edits_the_fields_sent_and_keeps_the_others(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    published = _publish(service, saved, run_id)

    edited = service.update_publication(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
        publication_input=PublicationUpdateInput.model_validate(
            {
                "summary": "A shorter summary.",
                "content": [{"type": "output", "output": "budgetary_impact"}],
                "show_past_versions": True,
            }
        ),
    )

    assert edited.summary == "A shorter summary."
    assert edited.content == [OutputBlock(type="output", output="budgetary_impact")]
    assert edited.show_past_versions is True
    assert edited.author_ids == published.author_ids
    assert edited.tags == published.tags
    assert edited.versions == published.versions
    assert edited.published_at == published.published_at


def test_a_page_has_no_credit_and_shows_its_picture_at_the_top_by_default(
    sessions,
) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)

    publication = _publish(service, saved, run_id)
    page = service.get_published_report(
        country_id="us", user_report_id=saved.user_report_id
    )

    assert (publication.image_credit, publication.hide_header_image) == (None, False)
    assert (page.image_credit, page.hide_header_image) == (None, False)


def test_both_reads_give_the_pictures_credit_and_where_it_shows(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)

    publication = _publish(
        service,
        saved,
        run_id,
        image_credit="Photo: Jane Doe / Unsplash",
        hide_header_image=True,
    )
    owner_read = service.get_publication(
        principal=saved.principal, country_id="us", user_report_id=saved.user_report_id
    )
    page = service.get_published_report(
        country_id="us", user_report_id=saved.user_report_id
    )

    for read in (publication, owner_read, page):
        assert read.image_credit == "Photo: Jane Doe / Unsplash"
        assert read.hide_header_image is True


def test_an_edit_removes_the_credit_with_null_and_otherwise_keeps_it(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    _publish(service, saved, run_id, image_credit="Photo: Jane Doe")

    other_edit = _edit(service, saved, summary="A shorter summary.")
    credited_again = _edit(
        service, saved, image_credit="Photo: John Roe", hide_header_image=True
    )
    removed = _edit(service, saved, image_credit=None)
    page = service.get_published_report(
        country_id="us", user_report_id=saved.user_report_id
    )

    assert other_edit.image_credit == "Photo: Jane Doe"
    assert credited_again.image_credit == "Photo: John Roe"
    assert removed.image_credit is None
    assert removed.hide_header_image is True
    assert page.image_credit is None
    with sessions() as session:
        stored = session.get(PublishedReport, saved.user_report_id)
        assert stored is not None
        assert stored.image_credit is None


def test_editing_or_moving_an_unpublished_report_is_not_found(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)

    with pytest.raises(PublicationNotFoundError):
        service.update_publication(
            principal=saved.principal,
            country_id="us",
            user_report_id=saved.user_report_id,
            publication_input=PublicationUpdateInput.model_validate({"tags": []}),
        )
    with pytest.raises(PublicationNotFoundError):
        _move(service, saved, run_id)
    with pytest.raises(PublicationNotFoundError):
        service.get_publication(
            principal=saved.principal,
            country_id="us",
            user_report_id=saved.user_report_id,
        )


def test_moving_to_a_newer_run_adds_a_version_newest_first(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    published = _publish(service, saved, run_id)
    newer_run_id = _add_newer_run(sessions, saved)

    moved = _move(service, saved, newer_run_id)

    assert [
        (version.run_id, version.policyengine_version) for version in moved.versions
    ] == [(newer_run_id, "4.3.0"), (run_id, "4.2.0")]
    assert moved.versions[1] == published.versions[0]
    assert moved.updated_at >= published.updated_at
    assert moved.content == published.content


def test_every_run_the_page_has_shown_is_listed_newest_first(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    first = _publish(service, saved, run_id)
    second_run_id = _add_newer_run(sessions, saved, days_later=1)
    third_run_id = _add_newer_run(sessions, saved, days_later=2)

    second = _move(service, saved, second_run_id)
    third = _move(service, saved, third_run_id)

    assert [
        (version.run_id, version.policyengine_version) for version in third.versions
    ] == [(third_run_id, "4.4.0"), (second_run_id, "4.3.0"), (run_id, "4.2.0")]
    assert third.versions[1:] == second.versions
    assert second.versions[1:] == first.versions
    assert third.versions[0].published_at == third.updated_at
    assert (
        service.get_publication(
            principal=saved.principal,
            country_id="us",
            user_report_id=saved.user_report_id,
        )
        == third
    )


def test_an_earlier_run_that_no_longer_exists_is_left_out(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    _publish(service, saved, run_id, show_past_versions=True)
    newer_run_id = _add_newer_run(sessions, saved)
    moved = _move(service, saved, newer_run_id)
    with sessions.begin() as session:
        session.execute(delete(ReportRun).where(col(ReportRun.id) == run_id))

    owner_read = service.get_publication(
        principal=saved.principal, country_id="us", user_report_id=saved.user_report_id
    )
    public_read = service.get_published_report(
        country_id="us", user_report_id=saved.user_report_id
    )

    assert owner_read.versions == public_read.versions == (moved.versions[0],)
    with pytest.raises(PublishedVersionNotFoundError):
        service.get_published_report(
            country_id="us", user_report_id=saved.user_report_id, run_id=run_id
        )


def test_an_earlier_budget_window_run_that_no_longer_exists_is_left_out(
    sessions,
) -> None:
    """A window run with no year is still listed; one that is gone isn't."""
    with sessions.begin() as session:
        report_id = store_report(session, budget_window_size=10)
        saved = store_saved_report(session, report_id=report_id)
        window_run_ids = [
            store_budget_window_run(session, report_id) for _run in range(3)
        ]
    gone_run_id, run_without_years_id, shown_run_id = window_run_ids
    service = published_report_service(sessions)
    _publish(service, saved, gone_run_id)
    _move(service, saved, run_without_years_id)
    _move(service, saved, shown_run_id)
    with sessions.begin() as session:
        session.execute(
            delete(ReportRun).where(
                col(ReportRun.budget_window_run_id).in_(window_run_ids[:2])
            )
        )
        session.execute(
            delete(BudgetWindowRun).where(col(BudgetWindowRun.id) == gone_run_id)
        )

    page = service.get_publication(
        principal=saved.principal, country_id="us", user_report_id=saved.user_report_id
    )

    assert [
        (version.run_id, version.policyengine_version) for version in page.versions
    ] == [(shown_run_id, "4.2.0"), (run_without_years_id, None)]


def test_moving_to_a_run_the_page_has_shown_is_refused(sessions) -> None:
    """Neither the run the page shows nor an earlier one is shown again."""
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    _publish(service, saved, run_id)

    with pytest.raises(PublicationRunAlreadyShownError):
        _move(service, saved, run_id)
    _move(service, saved, _add_newer_run(sessions, saved))
    with pytest.raises(PublicationRunAlreadyShownError):
        _move(service, saved, run_id)


def test_moving_to_a_run_that_has_not_succeeded_is_refused(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    _publish(service, saved, run_id)
    pending_run_id = _add_newer_run(sessions, saved, status=ReportRunStatus.PENDING)

    with pytest.raises(PublicationRunNotSucceededError):
        _move(service, saved, pending_run_id)


def test_withdrawing_removes_the_page_and_it_can_be_published_again(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    _publish(service, saved, run_id)

    service.withdraw_publication(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
    )

    with pytest.raises(PublicationNotFoundError):
        service.get_publication(
            principal=saved.principal,
            country_id="us",
            user_report_id=saved.user_report_id,
        )
    with pytest.raises(PublishedReportNotFoundError):
        service.get_published_report(
            country_id="us", user_report_id=saved.user_report_id
        )
    with pytest.raises(PublicationNotFoundError):
        service.withdraw_publication(
            principal=saved.principal,
            country_id="us",
            user_report_id=saved.user_report_id,
        )
    republished = _publish(service, saved, run_id)
    assert [version.run_id for version in republished.versions] == [run_id]


def test_only_the_owner_withdraws_a_page(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    _publish(service, saved, run_id)

    with pytest.raises(UserReportNotFoundError):
        service.withdraw_publication(
            principal=author_principal(),
            country_id="us",
            user_report_id=saved.user_report_id,
        )
    assert service.get_published_report(
        country_id="us", user_report_id=saved.user_report_id
    )


def test_anyone_reads_the_page_with_its_newest_run_and_no_owner(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions, baseline_reform_name="Plan A")
    reports = RecordingReportReader()
    service = published_report_service(sessions, reports)
    published = _publish(service, saved, run_id)

    page = service.get_published_report(
        country_id="us", user_report_id=saved.user_report_id
    )

    assert page.id == saved.user_report_id
    assert page.slug == published.slug
    assert page.country_id == "us"
    assert page.title == "Expanded child tax credit"
    assert page.summary == published.summary
    assert page.author_ids == published.author_ids
    assert page.tags == published.tags
    assert page.content == published.content
    assert page.show_past_versions is False
    assert page.saved_report.source_note == "From the chat"
    # The saved report's row holds the growth settings of its reform's indexed
    # changes, which a published page doesn't return.
    assert not hasattr(page.saved_report, "provisions")
    assert page.saved_report.budget_window_years is None
    assert page.saved_report.baseline_reform is not None
    assert page.saved_report.baseline_reform.name == "Plan A"
    assert page.version == published.versions[0]
    assert page.versions == published.versions
    assert page.published_at == published.published_at
    assert reports.calls == [
        {
            "country_id": "us",
            "report_id": saved.report_id,
            "run_id": run_id,
            "requester": None,
        }
    ]
    # The report reads with the saved report's name and none of its notes.
    assert page.report.label == "Expanded child tax credit"
    assert page.report.description is None
    assert page.report.run is not None
    assert page.report.run.id == run_id


def test_past_versions_are_readable_only_while_the_author_shows_them(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    reports = RecordingReportReader()
    service = published_report_service(sessions, reports)
    first_version = _publish(service, saved, run_id).versions[0]
    newer_run_id = _add_newer_run(sessions, saved)
    moved = _move(service, saved, newer_run_id)

    hidden = service.get_published_report(
        country_id="us", user_report_id=saved.user_report_id
    )
    with pytest.raises(PublishedVersionNotFoundError):
        service.get_published_report(
            country_id="us",
            user_report_id=saved.user_report_id,
            run_id=run_id,
        )
    service.update_publication(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
        publication_input=PublicationUpdateInput(show_past_versions=True),
    )
    past = service.get_published_report(
        country_id="us",
        user_report_id=saved.user_report_id,
        run_id=run_id,
    )

    assert hidden.version.run_id == newer_run_id
    assert hidden.versions == (moved.versions[0],)
    assert past.version == first_version
    assert past.versions == moved.versions
    assert past.report.run is not None
    assert past.report.run.id == run_id
    assert [call["run_id"] for call in reports.calls] == [newer_run_id, run_id]


def test_the_newest_version_is_readable_by_its_runs_id(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    newest = _publish(service, saved, run_id).versions[0]

    page = service.get_published_report(
        country_id="us", user_report_id=saved.user_report_id, run_id=run_id
    )

    assert page.version == newest


def test_a_run_the_page_has_not_shown_is_not_found(sessions) -> None:
    """A newer run of the page's own report isn't a version until the page moves."""
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    _publish(service, saved, run_id, show_past_versions=True)

    for other_run_id in (uuid4(), _add_newer_run(sessions, saved)):
        with pytest.raises(PublishedVersionNotFoundError):
            service.get_published_report(
                country_id="us",
                user_report_id=saved.user_report_id,
                run_id=other_run_id,
            )


def test_an_unpublished_or_other_countrys_page_is_not_found(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)

    with pytest.raises(PublishedReportNotFoundError):
        service.get_published_report(
            country_id="us", user_report_id=saved.user_report_id
        )
    _publish(service, saved, run_id)
    with pytest.raises(PublishedReportNotFoundError):
        service.get_published_report(
            country_id="uk", user_report_id=saved.user_report_id
        )


def test_a_published_saved_report_cannot_be_repointed(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    _publish(published_report_service(sessions), saved, run_id)
    with sessions.begin() as session:
        other_report_id = store_report(session)
    user_reports = V2UserReportService(UserReportDatabaseSession(sessions))

    with pytest.raises(PublishedUserReportRepointError):
        user_reports.patch_user_report(
            principal=saved.principal,
            country_id="us",
            association_id=saved.user_report_id,
            association_input=UserReportUpdateInput(report_id=other_report_id),
        )
    renamed = user_reports.patch_user_report(
        principal=saved.principal,
        country_id="us",
        association_id=saved.user_report_id,
        association_input=UserReportUpdateInput(
            name="A new title", report_id=saved.report_id
        ),
    )

    assert renamed.name == "A new title"
    assert renamed.report_id == saved.report_id


def test_an_unpublished_saved_report_can_be_repointed(sessions) -> None:
    saved, _run_id = _saved_report_with_run(sessions)
    with sessions.begin() as session:
        other_report_id = store_report(session)

    repointed = V2UserReportService(
        UserReportDatabaseSession(sessions)
    ).patch_user_report(
        principal=saved.principal,
        country_id="us",
        association_id=saved.user_report_id,
        association_input=UserReportUpdateInput(report_id=other_report_id),
    )

    assert repointed.report_id == other_report_id


def test_a_succeeded_forced_run_can_be_published(sessions) -> None:
    saved, _run_id = _saved_report_with_run(sessions)
    assert saved.report_id is not None
    with sessions.begin() as session:
        forced_run_id = store_report_run(session, saved.report_id, days_later=1)
        forced_run = session.get(ReportRun, forced_run_id)
        assert forced_run is not None
        forced_run.forced = True

    publication = _publish(published_report_service(sessions), saved, forced_run_id)

    assert [version.run_id for version in publication.versions] == [forced_run_id]


@pytest.mark.parametrize("name", [None, "", "   "])
def test_a_published_saved_reports_name_cannot_be_cleared(sessions, name) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    _publish(published_report_service(sessions), saved, run_id)
    user_reports = V2UserReportService(UserReportDatabaseSession(sessions))

    with pytest.raises(PublishedUserReportNameRequiredError):
        user_reports.patch_user_report(
            principal=saved.principal,
            country_id="us",
            association_id=saved.user_report_id,
            association_input=UserReportUpdateInput(name=name),
        )
    renamed = user_reports.patch_user_report(
        principal=saved.principal,
        country_id="us",
        association_id=saved.user_report_id,
        association_input=UserReportUpdateInput(name="A new title"),
    )

    assert renamed.name == "A new title"


def test_an_unpublished_saved_reports_name_can_be_cleared(sessions) -> None:
    saved, _run_id = _saved_report_with_run(sessions)

    unnamed = V2UserReportService(
        UserReportDatabaseSession(sessions)
    ).patch_user_report(
        principal=saved.principal,
        country_id="us",
        association_id=saved.user_report_id,
        association_input=UserReportUpdateInput(name=None),
    )

    assert unnamed.name is None


def test_a_signed_out_browser_owns_no_page_and_is_not_provisioned(sessions) -> None:
    saved, run_id = _saved_report_with_run(sessions)
    service = published_report_service(sessions)
    _publish(service, saved, run_id)
    browser = UnauthenticatedPrincipal(user_id=uuid4())

    for owner_operation in (
        service.get_publication,
        service.withdraw_publication,
    ):
        with pytest.raises(UserReportNotFoundError):
            owner_operation(
                principal=browser,
                country_id="us",
                user_report_id=saved.user_report_id,
            )
    with pytest.raises(UserReportNotFoundError):
        service.publish_report(
            principal=browser,
            country_id="us",
            user_report_id=saved.user_report_id,
            publication_input=PublicationCreateInput.model_validate(
                publication_body(run_id)
            ),
        )

    with sessions() as session:
        assert session.get(User, browser.user_id) is None
    assert service.get_published_report(
        country_id="us", user_report_id=saved.user_report_id
    )
