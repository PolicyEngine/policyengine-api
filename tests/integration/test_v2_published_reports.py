"""Published reports on migrated PostgreSQL, written and read as API v1's runtime role.

An author publishes a saved report showing one succeeded run of its report,
moves the page to newer runs as versions and withdraws it; anyone reads it.
The database deletes a published report with its saved report, and so with
its owner's account, refuses to repoint a published saved report to another
report, refuses two pages with one slug, and keeps the run a page shows,
which is one of its own report's. A page's card image is on its row, and the
database refuses an image that isn't a PNG, JPEG or WebP of at most 1 MiB
with its SHA-256, and stores the picture's credit, of at most 300
characters, and whether it shows only on the research page's card. A page
shows the households linked to its saved report, and charts of their runs'
extra calculations. The
revisions themselves are tested in ``test_alembic_v2_published_reports``,
``test_alembic_v2_published_report_images``,
``test_alembic_v2_published_reports_one_table`` and
``test_alembic_v2_published_report_image_credits``.
"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import col

from policyengine_api.data.v2.models import (
    BudgetWindowRun,
    HouseholdRunCalculation,
    PublishedReport,
    ReportRun,
    SimulationRun,
    User,
    UserHouseholdAssociation,
    UserReportAssociation,
    UserReportUserHousehold,
)
from policyengine_api.services.v2.associations.validators import (
    AssociationConflictError,
    AssociationNotFoundError,
)
from policyengine_api.services.v2.published_reports.database_session import (
    PublishedReportDatabaseSession,
)
from policyengine_api.services.v2.published_reports.services import (
    V2PublishedReportService,
)
from policyengine_api.services.v2.published_reports.types import (
    PublicationCreateInput,
    PublicationUpdateInput,
    PublicationVersionInput,
    PublishedImageSummary,
    PublishedImageUpload,
)
from policyengine_api.services.v2.stored_reports.database_session import (
    StoredReportDatabaseSession,
)
from policyengine_api.services.v2.stored_reports.services import V2StoredReportService
from policyengine_api.services.v2.user_reports.database_session import (
    UserReportDatabaseSession,
)
from policyengine_api.services.v2.user_reports.services import V2UserReportService
from policyengine_api.services.v2.user_reports.types import UserReportUpdateInput
from tests.fixtures.database_sessions import (
    recorded_statements,
)
from tests.fixtures.economy_results import us_economy_result
from tests.fixtures.integration.alembic_v2 import alembic_v2_config
from tests.integration.simulation_rows import add_row, refused
from tests.integration.stored_report_rows import (
    STARTED_AT,
    BudgetWindowYear,
    RunSettings,
    delete_catalog,
    store_budget_window_run,
    store_catalog,
    store_report,
    store_report_run,
)
from tests.integration.test_v2_household_reports import (
    store_household,
    store_household_report,
    succeeded_document,
)
from tests.integration.user_report_run_support import (
    CURRENT_VERSIONS,
    current_versions,
    store_signed_in_user,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from policyengine_api.services.v2.identity.types import UserPrincipal
    from tests.integration.conftest import ManagedV2Roles
    from tests.integration.stored_report_rows import CatalogRows, StoredReport

NEWER_VERSIONS = {**CURRENT_VERSIONS, "policyengine_version": "4.3.0"}
PUBLISHED_REPORT_KEY = "fk_published_reports_user_report_report"
REPORT_RUN_KEY = "fk_published_reports_report_run"
BUDGET_WINDOW_RUN_KEY = "fk_published_reports_budget_window_run"


@pytest.fixture
def owner_sessions(
    v2_owner_sessions: sessionmaker[Session],
) -> Iterator[sessionmaker[Session]]:
    """Yield the owner's Session factories on a database at head; leave it at head."""
    command.upgrade(alembic_v2_config(), "head")
    try:
        yield v2_owner_sessions
    finally:
        command.upgrade(alembic_v2_config(), "head")


@pytest.fixture
def catalog(owner_sessions: sessionmaker[Session]) -> Iterator[CatalogRows]:
    with owner_sessions.begin() as session:
        stored = store_catalog(session, "us")
    yield stored
    with owner_sessions.begin() as session:
        session.execute(
            delete(UserReportAssociation).where(
                col(UserReportAssociation.report_id).in_(stored.report_ids)
            )
        )
        delete_catalog(session, stored)


@pytest.fixture
def runtime_sessions(
    managed_v2_roles: ManagedV2Roles,
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
) -> sessionmaker[Session]:
    return v2_sessions_as_role(managed_v2_roles.runtime)


@pytest.fixture
def author(
    runtime_sessions: sessionmaker[Session], owner_sessions: sessionmaker[Session]
) -> Iterator[tuple[UserPrincipal, UUID]]:
    principal, user_id = store_signed_in_user(
        runtime_sessions, owner_sessions, user_type="author"
    )
    yield principal, user_id
    with owner_sessions.begin() as session:
        session.execute(delete(User).where(col(User.id) == user_id))


def _service(sessions: sessionmaker[Session]) -> V2PublishedReportService:
    return V2PublishedReportService(
        PublishedReportDatabaseSession(sessions),
        reports=V2StoredReportService(
            StoredReportDatabaseSession(sessions), current_versions=current_versions
        ),
    )


def _store_run(
    session: Session,
    catalog: CatalogRows,
    report: StoredReport,
    *,
    days_later: int = 0,
    versions: dict[str, str] = CURRENT_VERSIONS,
) -> UUID:
    return store_report_run(
        session,
        catalog,
        report,
        RunSettings(
            versions=versions,
            status="succeeded",
            created_at=STARTED_AT + timedelta(days=days_later),
        ),
        result=us_economy_result(),
    ).report_run_id


def _saved_report(session: Session, *, user_id: UUID, report_id: UUID) -> UUID:
    saved_report_id = uuid4()
    add_row(
        session,
        UserReportAssociation,
        id=saved_report_id,
        user_id=user_id,
        report_id=report_id,
        country_id="us",
        name="Expanded child tax credit",
        description="My own notes",
    )
    return saved_report_id


def _publication_input(
    run_id: UUID, *, slug: str | None = None
) -> PublicationCreateInput:
    """Return a page's fields, at a slug of its own unless one is given."""
    return PublicationCreateInput.model_validate(
        {
            "run_id": str(run_id),
            "slug": slug or f"child-tax-credit-{uuid4().hex}",
            "summary": "What a larger child tax credit costs.",
            "author_ids": ["nikhil-woodruff"],
            "tags": ["us"],
            "content": [{"type": "output", "output": "budgetary_impact"}],
        }
    )


def _page_count(owner_sessions: sessionmaker[Session], user_report_id: UUID) -> int:
    with owner_sessions() as session:
        count = session.scalar(
            select(func.count())
            .select_from(PublishedReport)
            .where(col(PublishedReport.user_report_id) == user_report_id)
        )
    return int(count or 0)


def _add_page(session: Session, **changes: object) -> None:
    """Insert a page's row as given, around the publishing service's own checks."""
    values: dict[str, object] = {
        "slug": f"flat-tax-{uuid4().hex}",
        "summary": "Who gains from a flat tax.",
        "author_ids": ["nikhil-woodruff"],
        "tags": [],
        "content": [],
        "run_published_at": STARTED_AT,
        **changes,
    }
    add_row(session, PublishedReport, **values)


def _set_columns(session: Session, user_report_id: UUID, **columns: object) -> None:
    """Change columns of a page's row, around the publishing service's checks."""
    session.execute(
        update(PublishedReport)
        .where(col(PublishedReport.user_report_id) == user_report_id)
        .values(**columns)
    )


@pytest.fixture
def published(
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    catalog: CatalogRows,
    author: tuple[UserPrincipal, UUID],
) -> dict[str, Any]:
    """Publish an author's saved report as the runtime role, with one run of it."""
    principal, user_id = author
    with owner_sessions.begin() as session:
        report = store_report(session, catalog)
        run_id = _store_run(session, catalog, report)
        newer_run_id = _store_run(
            session, catalog, report, days_later=1, versions=NEWER_VERSIONS
        )
        user_report_id = _saved_report(
            session, user_id=user_id, report_id=report.report_id
        )
    _service(runtime_sessions).publish_report(
        principal=principal,
        country_id="us",
        user_report_id=user_report_id,
        publication_input=_publication_input(run_id),
    )
    return {
        "principal": principal,
        "user_id": user_id,
        "report": report,
        "run_id": run_id,
        "newer_run_id": newer_run_id,
        "user_report_id": user_report_id,
    }


def test_an_author_publishes_moves_and_withdraws_a_page(
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    published: dict[str, Any],
) -> None:
    service = _service(runtime_sessions)
    principal = published["principal"]
    user_report_id = published["user_report_id"]

    first = service.get_published_report(country_id="us", user_report_id=user_report_id)
    moved = service.add_publication_version(
        principal=principal,
        country_id="us",
        user_report_id=user_report_id,
        version_input=PublicationVersionInput(run_id=published["newer_run_id"]),
    )
    service.update_publication(
        principal=principal,
        country_id="us",
        user_report_id=user_report_id,
        publication_input=PublicationUpdateInput(show_past_versions=True),
    )
    newest = service.get_published_report(
        country_id="us", user_report_id=user_report_id
    )
    past = service.get_published_report(
        country_id="us",
        user_report_id=user_report_id,
        run_id=published["run_id"],
    )
    service.withdraw_publication(
        principal=principal, country_id="us", user_report_id=user_report_id
    )

    assert first.title == "Expanded child tax credit"
    assert first.report.label == "Expanded child tax credit"
    assert first.report.description is None
    assert first.report.run is not None
    assert first.report.run.id == published["run_id"]
    assert first.report.result is not None
    assert [version.policyengine_version for version in moved.versions] == [
        "4.3.0",
        "4.2.0",
    ]
    assert newest.report.run is not None
    assert newest.report.run.id == published["newer_run_id"]
    assert past.report.run is not None
    assert past.report.run.id == published["run_id"]
    assert [version.run_id for version in past.versions] == [
        published["newer_run_id"],
        published["run_id"],
    ]
    assert _page_count(owner_sessions, user_report_id) == 0


def test_an_author_credits_the_picture_and_removes_the_credit(
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    published: dict[str, Any],
) -> None:
    """The credit counts characters, not bytes: 300 of two bytes each fit."""
    service = _service(runtime_sessions)
    principal = published["principal"]
    user_report_id = published["user_report_id"]
    longest_credit = "é" * 300

    unset = service.get_published_report(country_id="us", user_report_id=user_report_id)
    service.update_publication(
        principal=principal,
        country_id="us",
        user_report_id=user_report_id,
        publication_input=PublicationUpdateInput(
            image_credit=longest_credit, hide_header_image=True
        ),
    )
    owner_read = service.get_publication(
        principal=principal, country_id="us", user_report_id=user_report_id
    )
    page = service.get_published_report(country_id="us", user_report_id=user_report_id)
    removed = service.update_publication(
        principal=principal,
        country_id="us",
        user_report_id=user_report_id,
        publication_input=PublicationUpdateInput.model_validate({"image_credit": None}),
    )

    assert (unset.image_credit, unset.hide_header_image) == (None, False)
    for read in (owner_read, page):
        assert read.image_credit == longest_credit
        assert read.hide_header_image is True
    assert (removed.image_credit, removed.hide_header_image) == (None, True)
    with owner_sessions() as session:
        stored = session.execute(
            select(
                col(PublishedReport.image_credit),
                col(PublishedReport.hide_header_image),
            ).where(col(PublishedReport.user_report_id) == user_report_id)
        ).one()
    assert tuple(stored) == (None, True)


def test_deleting_the_saved_report_deletes_its_page(
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    published: dict[str, Any],
) -> None:
    V2UserReportService(UserReportDatabaseSession(runtime_sessions)).delete_user_report(
        principal=published["principal"],
        country_id="us",
        association_id=published["user_report_id"],
    )

    assert _page_count(owner_sessions, published["user_report_id"]) == 0


def test_deleting_the_account_deletes_its_page(
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    published: dict[str, Any],
) -> None:
    # As the account deletion's connector deletes the user.
    with runtime_sessions.begin() as session:
        session.execute(delete(User).where(col(User.id) == published["user_id"]))

    assert _page_count(owner_sessions, published["user_report_id"]) == 0


def test_the_database_refuses_to_repoint_a_published_saved_report(
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    catalog: CatalogRows,
    published: dict[str, Any],
) -> None:
    with owner_sessions.begin() as session:
        other_report_id = store_report(session, catalog).report_id

    with (
        runtime_sessions.begin() as session,
        refused(session, IntegrityError, match=PUBLISHED_REPORT_KEY),
    ):
        session.execute(
            update(UserReportAssociation)
            .where(col(UserReportAssociation.id) == published["user_report_id"])
            .values(report_id=other_report_id)
        )
    with (
        runtime_sessions.begin() as session,
        refused(session, IntegrityError, match=PUBLISHED_REPORT_KEY),
    ):
        session.execute(
            update(UserReportAssociation)
            .where(col(UserReportAssociation.id) == published["user_report_id"])
            .values(report_id=None, legacy_report_id=615)
        )
    with runtime_sessions.begin() as session:
        session.execute(
            update(UserReportAssociation)
            .where(col(UserReportAssociation.id) == published["user_report_id"])
            .values(name="A new title")
        )
    assert _page_count(owner_sessions, published["user_report_id"]) == 1


def test_the_run_a_page_shows_cannot_be_deleted(
    owner_sessions: sessionmaker[Session], published: dict[str, Any]
) -> None:
    with (
        owner_sessions.begin() as session,
        refused(session, IntegrityError, match=REPORT_RUN_KEY),
    ):
        session.execute(
            delete(ReportRun).where(col(ReportRun.id) == published["run_id"])
        )

    with owner_sessions() as session:
        assert session.get(ReportRun, published["run_id"]) is not None


def test_an_earlier_run_that_is_gone_is_left_out_of_the_page(
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    published: dict[str, Any],
) -> None:
    """The database keeps only the run shown now; the page skips one that is gone."""
    service = _service(runtime_sessions)
    principal = published["principal"]
    user_report_id = published["user_report_id"]
    moved = service.add_publication_version(
        principal=principal,
        country_id="us",
        user_report_id=user_report_id,
        version_input=PublicationVersionInput(run_id=published["newer_run_id"]),
    )
    assert len(moved.versions) == 2
    with owner_sessions.begin() as session:
        session.execute(
            delete(ReportRun).where(col(ReportRun.id) == published["run_id"])
        )

    page = service.get_publication(
        principal=principal, country_id="us", user_report_id=user_report_id
    )

    assert page.versions == moved.versions[:1]


def test_a_second_page_of_one_saved_report_is_refused(
    owner_sessions: sessionmaker[Session], published: dict[str, Any]
) -> None:
    """The primary key holds a page per saved report, behind the row lock."""
    with (
        owner_sessions.begin() as session,
        refused(session, IntegrityError, match="pk_published_reports"),
    ):
        _add_page(
            session,
            user_report_id=published["user_report_id"],
            report_id=published["report"].report_id,
            report_run_id=published["run_id"],
        )

    assert _page_count(owner_sessions, published["user_report_id"]) == 1


def test_two_pages_cannot_have_one_slug(
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    published: dict[str, Any],
) -> None:
    """The service refuses a taken slug, and the database refuses one that races it."""
    service = _service(runtime_sessions)
    slug = service.get_published_report(
        country_id="us", user_report_id=published["user_report_id"]
    ).slug
    with owner_sessions.begin() as session:
        second_id = _saved_report(
            session,
            user_id=published["user_id"],
            report_id=published["report"].report_id,
        )

    with pytest.raises(AssociationConflictError, match=slug):
        service.publish_report(
            principal=published["principal"],
            country_id="us",
            user_report_id=second_id,
            publication_input=_publication_input(published["run_id"], slug=slug),
        )
    with (
        runtime_sessions.begin() as session,
        refused(session, IntegrityError, match="uq_published_reports_slug"),
    ):
        _add_page(
            session,
            user_report_id=second_id,
            report_id=published["report"].report_id,
            report_run_id=published["run_id"],
            slug=slug,
        )

    assert _page_count(owner_sessions, second_id) == 0


def test_an_earlier_slug_finds_the_page_until_it_is_withdrawn(
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    published: dict[str, Any],
) -> None:
    """``earlier_slugs`` is searched as the text PostgreSQL gives of its JSON."""
    service = _service(runtime_sessions)
    principal = published["principal"]
    user_report_id = published["user_report_id"]
    first_slug = service.get_published_report(
        country_id="us", user_report_id=user_report_id
    ).slug
    second_slug, third_slug = (f"flat-tax-{uuid4().hex}" for _slug in range(2))

    def found(slug: str) -> list[tuple[UUID, str]]:
        listing = service.list_published_reports(
            country_id="us", slug=slug, offset=0, limit=100
        )
        return [(card.id, card.slug) for card in listing.items]

    for slug in (second_slug, third_slug):
        service.update_publication(
            principal=principal,
            country_id="us",
            user_report_id=user_report_id,
            publication_input=PublicationUpdateInput(slug=slug),
        )
    with owner_sessions.begin() as session:
        second_id = _saved_report(
            session,
            user_id=published["user_id"],
            report_id=published["report"].report_id,
        )
    with pytest.raises(AssociationConflictError, match=first_slug):
        service.publish_report(
            principal=principal,
            country_id="us",
            user_report_id=second_id,
            publication_input=_publication_input(published["run_id"], slug=first_slug),
        )

    for slug in (first_slug, second_slug, third_slug):
        assert found(slug) == [(user_report_id, third_slug)], slug
    assert found(first_slug[:-1]) == []
    service.withdraw_publication(
        principal=principal, country_id="us", user_report_id=user_report_id
    )
    for slug in (first_slug, second_slug, third_slug):
        assert found(slug) == [], slug


@pytest.mark.parametrize("runs", ["none", "both"])
def test_a_page_names_exactly_one_run(
    owner_sessions: sessionmaker[Session],
    catalog: CatalogRows,
    published: dict[str, Any],
    runs: str,
) -> None:
    with owner_sessions.begin() as session:
        window_run_id = store_budget_window_run(
            session,
            catalog,
            published["report"],
            RunSettings(
                versions=CURRENT_VERSIONS, status="succeeded", created_at=STARTED_AT
            ),
        )
    with (
        owner_sessions.begin() as session,
        refused(session, IntegrityError, match="ck_published_reports_one_run"),
    ):
        _set_columns(
            session,
            published["user_report_id"],
            report_run_id=None if runs == "none" else published["newer_run_id"],
            budget_window_run_id=None if runs == "none" else window_run_id,
        )


@pytest.mark.parametrize("kind", ["report run", "budget window run"])
def test_a_page_cannot_show_a_run_of_another_report(
    owner_sessions: sessionmaker[Session],
    catalog: CatalogRows,
    published: dict[str, Any],
    kind: str,
) -> None:
    succeeded = RunSettings(
        versions=CURRENT_VERSIONS, status="succeeded", created_at=STARTED_AT
    )
    with owner_sessions.begin() as session:
        if kind == "report run":
            other_report = store_report(session, catalog)
            run_id = _store_run(session, catalog, other_report)
            runs = {"report_run_id": run_id}
        else:
            other_report = store_report(session, catalog, budget_window_size=2)
            run_id = store_budget_window_run(session, catalog, other_report, succeeded)
            runs = {"report_run_id": None, "budget_window_run_id": run_id}
    key = REPORT_RUN_KEY if kind == "report run" else BUDGET_WINDOW_RUN_KEY

    with (
        owner_sessions.begin() as session,
        refused(session, IntegrityError, match=key),
    ):
        _set_columns(session, published["user_report_id"], **runs)


def _locks(statements: list[str], table: str) -> bool:
    """Return whether a statement selected from ``table`` FOR UPDATE."""
    return any(
        statement.lstrip().upper().startswith("SELECT")
        and f"FROM {table}" in statement
        and "FOR UPDATE" in statement
        for statement in statements
    )


def test_writes_lock_the_rows_they_check(
    runtime_sessions: sessionmaker[Session], published: dict[str, Any]
) -> None:
    """Each write locks what it checks, so a concurrent write waits for it.

    A publish and a saved report's edit lock the saved report, so a name
    can't be cleared while a publish reads it; an edit, a move and a
    withdrawal lock the page, so none of them runs on a page another has
    just withdrawn.
    """
    service = _service(runtime_sessions)
    principal = published["principal"]
    user_report_id = published["user_report_id"]
    owner_operations = {
        "edit": lambda: service.update_publication(
            principal=principal,
            country_id="us",
            user_report_id=user_report_id,
            publication_input=PublicationUpdateInput(show_past_versions=True),
        ),
        "move": lambda: service.add_publication_version(
            principal=principal,
            country_id="us",
            user_report_id=user_report_id,
            version_input=PublicationVersionInput(run_id=published["newer_run_id"]),
        ),
        "withdraw": lambda: service.withdraw_publication(
            principal=principal, country_id="us", user_report_id=user_report_id
        ),
        "publish": lambda: service.publish_report(
            principal=principal,
            country_id="us",
            user_report_id=user_report_id,
            publication_input=_publication_input(published["run_id"]),
        ),
        "rename": lambda: V2UserReportService(
            UserReportDatabaseSession(runtime_sessions)
        ).patch_user_report(
            principal=principal,
            country_id="us",
            association_id=user_report_id,
            association_input=UserReportUpdateInput(name="A new title"),
        ),
    }
    locked: dict[str, tuple[bool, bool]] = {}
    for name, operation in owner_operations.items():
        with recorded_statements(runtime_sessions) as statements:
            operation()
        locked[name] = (
            _locks(statements, "published_reports"),
            _locks(statements, "user_report_associations"),
        )

    assert locked == {
        "edit": (True, False),
        "move": (True, False),
        "withdraw": (True, False),
        "publish": (False, True),
        "rename": (False, True),
    }


def test_a_budget_window_is_published_with_its_window_run(
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    catalog: CatalogRows,
    author: tuple[UserPrincipal, UUID],
) -> None:
    principal, user_id = author
    succeeded = RunSettings(
        versions=CURRENT_VERSIONS, status="succeeded", created_at=STARTED_AT
    )
    with owner_sessions.begin() as session:
        window = store_report(session, catalog, budget_window_size=2)
        window_run_id = store_budget_window_run(session, catalog, window, succeeded)
        for year in (2026, 2027):
            store_report_run(
                session,
                catalog,
                window,
                replace(
                    succeeded,
                    budget_window_year=BudgetWindowYear(
                        budget_window_run_id=window_run_id, year=year
                    ),
                ),
                result=us_economy_result(),
            )
        user_report_id = _saved_report(
            session, user_id=user_id, report_id=window.report_id
        )

    publication = _service(runtime_sessions).publish_report(
        principal=principal,
        country_id="us",
        user_report_id=user_report_id,
        publication_input=_publication_input(window_run_id),
    )

    assert [
        (version.run_id, version.policyengine_version)
        for version in publication.versions
    ] == [(window_run_id, CURRENT_VERSIONS["policyengine_version"])]
    page = _service(runtime_sessions).get_published_report(
        country_id="us", user_report_id=user_report_id
    )
    assert page.report.kind == "budget_window"
    assert page.report.label == "Expanded child tax credit"
    assert page.report.run is not None
    assert page.report.run.id == window_run_id
    assert page.report.result is not None
    with (
        owner_sessions.begin() as session,
        refused(session, IntegrityError, match=BUDGET_WINDOW_RUN_KEY),
    ):
        session.execute(
            delete(ReportRun).where(
                col(ReportRun.budget_window_run_id) == window_run_id
            )
        )
        session.execute(
            delete(BudgetWindowRun).where(col(BudgetWindowRun.id) == window_run_id)
        )


PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _store_card_image(
    sessions: sessionmaker[Session], user_report_id: UUID, **changes: object
) -> None:
    """Store a PNG card image on the page's row, with any column changed."""
    with sessions.begin() as session:
        _set_columns(session, user_report_id, **{**_png_columns(), **changes})


def _png_columns() -> dict[str, object]:
    return {
        "image_media_type": "image/png",
        "image_sha256": hashlib.sha256(PNG_BYTES).hexdigest(),
        "image_data": PNG_BYTES,
    }


def _stored_image(
    owner_sessions: sessionmaker[Session], user_report_id: UUID
) -> tuple[str | None, str | None, bytes | None]:
    """Return the page's three card image columns."""
    with owner_sessions() as session:
        row = session.execute(
            select(
                col(PublishedReport.image_media_type),
                col(PublishedReport.image_sha256),
                col(PublishedReport.image_data),
            ).where(col(PublishedReport.user_report_id) == user_report_id)
        ).one()
    return row[0], row[1], row[2]


NO_IMAGE = (None, None, None)


@pytest.mark.parametrize(
    "deletion", ["withdraw the page", "delete the saved report", "delete the account"]
)
def test_a_card_image_is_deleted_with_its_page(
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    published: dict[str, Any],
    deletion: str,
) -> None:
    user_report_id = published["user_report_id"]
    _store_card_image(runtime_sessions, user_report_id)

    if deletion == "withdraw the page":
        _service(runtime_sessions).withdraw_publication(
            principal=published["principal"],
            country_id="us",
            user_report_id=user_report_id,
        )
    elif deletion == "delete the saved report":
        V2UserReportService(
            UserReportDatabaseSession(runtime_sessions)
        ).delete_user_report(
            principal=published["principal"],
            country_id="us",
            association_id=user_report_id,
        )
    else:
        with runtime_sessions.begin() as session:
            session.execute(delete(User).where(col(User.id) == published["user_id"]))

    assert _page_count(owner_sessions, user_report_id) == 0


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        (
            {"image_media_type": "image/svg+xml"},
            "ck_published_reports_image_media_type",
        ),
        ({"image_media_type": "image/gif"}, "ck_published_reports_image_media_type"),
        (
            {"image_sha256": hashlib.sha256(PNG_BYTES).hexdigest().upper()},
            "ck_published_reports_image_sha256",
        ),
        ({"image_sha256": "0" * 63}, "ck_published_reports_image_sha256"),
        (
            {"image_data": PNG_BYTES + b"\x00" * (1024 * 1024 - len(PNG_BYTES) + 1)},
            "ck_published_reports_image_size",
        ),
        ({"image_media_type": None}, "ck_published_reports_image_whole"),
        ({"image_sha256": None}, "ck_published_reports_image_whole"),
        ({"image_data": None}, "ck_published_reports_image_whole"),
    ],
)
def test_the_database_refuses_a_malformed_card_image(
    owner_sessions: sessionmaker[Session],
    published: dict[str, Any],
    changes: dict[str, object],
    constraint: str,
) -> None:
    with (
        owner_sessions.begin() as session,
        refused(session, IntegrityError, match=constraint),
    ):
        _set_columns(
            session, published["user_report_id"], **{**_png_columns(), **changes}
        )

    assert _stored_image(owner_sessions, published["user_report_id"]) == NO_IMAGE


def test_an_image_of_exactly_one_mebibyte_is_stored(
    owner_sessions: sessionmaker[Session], published: dict[str, Any]
) -> None:
    largest = PNG_BYTES + b"\x00" * (1024 * 1024 - len(PNG_BYTES))
    digest = hashlib.sha256(largest).hexdigest()

    _store_card_image(
        owner_sessions,
        published["user_report_id"],
        image_data=largest,
        image_sha256=digest,
    )

    assert _stored_image(owner_sessions, published["user_report_id"]) == (
        "image/png",
        digest,
        largest,
    )


def test_an_author_uploads_replaces_and_removes_the_card_image(
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    published: dict[str, Any],
) -> None:
    service = _service(runtime_sessions)
    principal = published["principal"]
    user_report_id = published["user_report_id"]
    jpeg_bytes = b"\xff\xd8\xff\xe0" + b"\x00" * 64

    uploaded = service.put_publication_image(
        principal=principal,
        country_id="us",
        user_report_id=user_report_id,
        image=PublishedImageUpload(declared_media_type="image/png", data=PNG_BYTES),
    )
    replaced = service.put_publication_image(
        principal=principal,
        country_id="us",
        user_report_id=user_report_id,
        image=PublishedImageUpload(declared_media_type="image/jpeg", data=jpeg_bytes),
    )
    stored = service.get_published_report_image(
        country_id="us", user_report_id=user_report_id
    )
    page = service.get_published_report(country_id="us", user_report_id=user_report_id)
    owner_read = service.get_publication(
        principal=principal, country_id="us", user_report_id=user_report_id
    )
    service.remove_publication_image(
        principal=principal, country_id="us", user_report_id=user_report_id
    )

    assert uploaded.sha256 == hashlib.sha256(PNG_BYTES).hexdigest()
    assert (replaced.media_type, replaced.size_bytes) == ("image/jpeg", len(jpeg_bytes))
    assert (stored.media_type, stored.data) == ("image/jpeg", jpeg_bytes)
    expected = PublishedImageSummary(
        media_type="image/jpeg", sha256=hashlib.sha256(jpeg_bytes).hexdigest()
    )
    assert page.image == expected
    assert owner_read.image == expected
    assert owner_read.updated_at == replaced.updated_at
    assert _stored_image(owner_sessions, user_report_id) == NO_IMAGE
    assert _page_count(owner_sessions, user_report_id) == 1


def test_card_image_writes_lock_the_page(
    runtime_sessions: sessionmaker[Session], published: dict[str, Any]
) -> None:
    """An upload and a removal lock the page, so neither runs on a withdrawn page."""
    service = _service(runtime_sessions)
    principal = published["principal"]
    user_report_id = published["user_report_id"]

    with recorded_statements(runtime_sessions) as upload_statements:
        service.put_publication_image(
            principal=principal,
            country_id="us",
            user_report_id=user_report_id,
            image=PublishedImageUpload(declared_media_type="image/png", data=PNG_BYTES),
        )
    with recorded_statements(runtime_sessions) as removal_statements:
        service.remove_publication_image(
            principal=principal, country_id="us", user_report_id=user_report_id
        )

    assert _locks(upload_statements, "published_reports")
    assert _locks(removal_statements, "published_reports")


def test_anyone_lists_the_page_as_a_card_without_reading_its_content(
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    published: dict[str, Any],
) -> None:
    """The listing reads each card's fields, not the page's content or image bytes."""
    service = _service(runtime_sessions)
    principal = published["principal"]
    user_report_id = published["user_report_id"]
    service.put_publication_image(
        principal=principal,
        country_id="us",
        user_report_id=user_report_id,
        image=PublishedImageUpload(declared_media_type="image/png", data=PNG_BYTES),
    )
    first = service.get_publication(
        principal=principal, country_id="us", user_report_id=user_report_id
    )
    moved = service.add_publication_version(
        principal=principal,
        country_id="us",
        user_report_id=user_report_id,
        version_input=PublicationVersionInput(run_id=published["newer_run_id"]),
    )

    with recorded_statements(runtime_sessions) as statements:
        listing = service.list_published_reports(country_id="us", offset=0, limit=500)

    cards = [card for card in listing.items if card.id == user_report_id]
    assert len(cards) == 1
    (card,) = cards
    assert card.title == "Expanded child tax credit"
    assert card.summary == "What a larger child tax credit costs."
    assert (card.author_ids, card.tags) == (["nikhil-woodruff"], ["us"])
    assert card.image == PublishedImageSummary(
        media_type="image/png", sha256=hashlib.sha256(PNG_BYTES).hexdigest()
    )
    assert card.report_data_last_modified == moved.versions[0].published_at
    assert card.report_data_last_modified > first.versions[0].published_at
    selected = " ".join(
        statement for statement in statements if "SELECT" in statement.upper()
    )
    assert "published_reports.content" not in selected
    assert "image_data" not in selected


def test_image_writes_and_the_image_summary_never_read_the_stored_bytes(
    runtime_sessions: sessionmaker[Session], published: dict[str, Any]
) -> None:
    """Replacing, removing and revalidating an image read only its type and digest."""
    service = _service(runtime_sessions)
    principal = published["principal"]
    user_report_id = published["user_report_id"]
    service.put_publication_image(
        principal=principal,
        country_id="us",
        user_report_id=user_report_id,
        image=PublishedImageUpload(declared_media_type="image/png", data=PNG_BYTES),
    )

    with recorded_statements(runtime_sessions) as statements:
        service.put_publication_image(
            principal=principal,
            country_id="us",
            user_report_id=user_report_id,
            image=PublishedImageUpload(declared_media_type="image/png", data=PNG_BYTES),
        )
        summary = service.get_published_report_image_summary(
            country_id="us", user_report_id=user_report_id
        )
        service.remove_publication_image(
            principal=principal, country_id="us", user_report_id=user_report_id
        )

    assert summary.sha256 == hashlib.sha256(PNG_BYTES).hexdigest()
    selected = " ".join(
        statement
        for statement in statements
        if statement.lstrip().upper().startswith("SELECT")
    )
    assert "image_data" not in selected


def test_the_listing_orders_and_pages_the_countrys_cards(
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    catalog: CatalogRows,
    author: tuple[UserPrincipal, UUID],
) -> None:
    """Newest report data first, then by ID; has_more says whether more follow."""
    principal, user_id = author
    service = _service(runtime_sessions)
    page_ids: list[UUID] = []
    for _page in range(3):
        with owner_sessions.begin() as session:
            report = store_report(session, catalog)
            run_id = _store_run(session, catalog, report)
            page_id = _saved_report(
                session, user_id=user_id, report_id=report.report_id
            )
        service.publish_report(
            principal=principal,
            country_id="us",
            user_report_id=page_id,
            publication_input=_publication_input(run_id),
        )
        page_ids.append(page_id)
    # The second and third pages' report data changed at the same moment,
    # after the first's.
    changed_at = STARTED_AT + timedelta(days=30)
    with owner_sessions.begin() as session:
        session.execute(
            update(PublishedReport)
            .where(col(PublishedReport.user_report_id) == page_ids[0])
            .values(run_published_at=changed_at - timedelta(days=1))
        )
        session.execute(
            update(PublishedReport)
            .where(col(PublishedReport.user_report_id).in_(page_ids[1:]))
            .values(run_published_at=changed_at)
        )

    cards = [
        card
        for card in service.list_published_reports(
            country_id="us", offset=0, limit=500
        ).items
        if card.id in page_ids
    ]
    first_two = service.list_published_reports(country_id="us", offset=0, limit=2)

    tied_newest_first = sorted(page_ids[1:], reverse=True)
    assert [card.id for card in cards] == [*tied_newest_first, page_ids[0]]
    assert [card.report_data_last_modified for card in cards] == [
        changed_at,
        changed_at,
        changed_at - timedelta(days=1),
    ]
    assert first_two.has_more
    assert len(first_two.items) == 2


EARNINGS_VARIATION = [
    [{"name": "employment_income", "count": 401, "min": 0, "max": 200_000}]
]
CALCULATED_HOUSEHOLD = {"people": {"you": {"marginal_tax_rate": {"2026": [0.0, 0.3]}}}}


def _store_calculation(
    session: Session, simulation_run_id: UUID, *, across_earnings: bool
) -> str:
    """Store a succeeded extra calculation of a side's run, and return its ID."""
    run = session.get(SimulationRun, simulation_run_id)
    assert run is not None
    calculation = HouseholdRunCalculation(
        simulation_run_id=run.id,
        simulation_id=run.simulation_id,
        variables=["employment_income", "marginal_tax_rate"],
        axes=EARNINGS_VARIATION if across_earnings else None,
        key_version=1,
        calculation_key=hashlib.sha256(uuid4().bytes).hexdigest(),
        status="succeeded",
        result=succeeded_document(CALCULATED_HOUSEHOLD),
        started_at=STARTED_AT,
        completed_at=STARTED_AT + timedelta(minutes=1),
    )
    session.add(calculation)
    session.flush()
    return str(calculation.id)


def _store_household_chart_card(
    session: Session, catalog: CatalogRows, published: dict[str, Any]
) -> dict[str, Any]:
    """Link a household to the published saved report, and return its chart's card."""
    household_id = store_household(session, catalog)
    household = store_household_report(session, catalog, household_id)
    user_household_id = uuid4()
    owner = {"user_id": published["user_id"], "country_id": "us"}
    add_row(
        session,
        UserHouseholdAssociation,
        id=user_household_id,
        household_id=household_id,
        **owner,
    )
    add_row(
        session,
        UserReportUserHousehold,
        id=uuid4(),
        user_report_id=published["user_report_id"],
        user_household_id=user_household_id,
        year=2026,
        report_id=household.report_id,
        current_report_run_id=household.report_run_id,
        **owner,
    )
    run = session.get(ReportRun, household.report_run_id)
    assert run is not None
    assert run.reform_simulation_run_id is not None
    side_runs = {
        "baseline": run.baseline_simulation_run_id,
        "reform": run.reform_simulation_run_id,
    }
    across_earnings, at_own_earnings = (
        {
            side: _store_calculation(session, run_id, across_earnings=across)
            for side, run_id in side_runs.items()
        }
        for across in (True, False)
    )
    return {
        "type": "output",
        "output": "household_earnings_chart",
        "width": "full",
        "caption": None,
        "side_text": None,
        "household": {
            "report_id": str(household.report_id),
            "run_id": str(household.report_run_id),
            "name": "Married couple, two children",
        },
        "chart": {
            "variable": "marginal_tax_rate",
            "across_earnings": across_earnings,
            "at_own_earnings": at_own_earnings,
        },
    }


def test_a_page_shows_a_household_and_its_chart_in_every_version_that_had_them(
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    catalog: CatalogRows,
    published: dict[str, Any],
) -> None:
    """The checks read the links, runs and calculations, but no result, as API v1."""
    service = _service(runtime_sessions)
    page = {"country_id": "us", "user_report_id": published["user_report_id"]}
    owned_page = {"principal": published["principal"], **page}
    with owner_sessions.begin() as session:
        card = _store_household_chart_card(session, catalog, published)
        unlinked = store_household_report(
            session, catalog, store_household(session, catalog)
        )
    edit = PublicationUpdateInput.model_validate(
        {"content": [card], "show_past_versions": True}
    )
    unlinked_household = {
        "report_id": str(unlinked.report_id),
        "run_id": str(unlinked.report_run_id),
        "name": "The Lees",
    }

    with recorded_statements(runtime_sessions) as statements:
        service.update_publication(**owned_page, publication_input=edit)
    service.add_publication_version(
        **owned_page,
        version_input=PublicationVersionInput(run_id=published["newer_run_id"]),
    )
    with pytest.raises(AssociationNotFoundError, match="isn't on this saved report"):
        service.update_publication(
            **owned_page,
            publication_input=PublicationUpdateInput.model_validate(
                {"content": [{**card, "household": unlinked_household}]}
            ),
        )

    for run_id in (published["newer_run_id"], published["run_id"]):
        version = service.get_published_report(**page, run_id=run_id)
        assert [block.model_dump(mode="json") for block in version.content] == [card]
    calculation_reads = [
        statement
        for statement in statements
        if "household_run_calculations" in statement
    ]
    assert len(calculation_reads) == 1
    assert "household_run_calculations.result" not in calculation_reads[0]
