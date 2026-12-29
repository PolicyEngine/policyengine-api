"""Publish saved reports as public pages, and read them publicly.

An author or admin publishes one of their saved reports, showing one
succeeded run of the report it names (a budget window's budget-window run),
with a slug, summary, authors, tags and content of its own. The route
requires the user type; this service requires that the principal owns the saved report,
in the country, and never provisions a signed-out browser's user. The owner
edits the page's fields, moves it to another succeeded run of the report as
a new version, reads it with every version, and withdraws it, which deletes
its one row: its slugs, versions and card image. A saved report is published
at most once, and a page shows each run at most once.

The page's cards may show the saved report's households, each at one run of
its household report, and charts of those runs; a published household
report's may show charts of its own run. Each write of the content checks
them (``card_checks``). Each version keeps the household runs and charts it
showed, while the page's arrangement, texts and household names serve every
version.

The page's slug is the last part of its address. No other page, of either
country, may take it, nor one the page had before: an earlier slug stays the
page's, so an older link still finds it, until the page is withdrawn. The
database refuses two pages with one current slug; this service also looks
among the earlier ones.

The owner, when author or admin (the route checks the type), uploads the
page's card image, a PNG, JPEG or WebP of at most 1 MiB, replaces it by
uploading again, and removes it; each sets the page's last change, and
withdrawing the page deletes it. The owner's and anyone's reads of a page
name its card image's type and SHA-256, and anyone reads the image itself,
or its type and SHA-256 alone, as a reader who may hold it already needs.
Anyone also lists a country's published reports as the research page's
cards, or finds the one that has or had a slug.

Anyone reads a published report by its saved report's ID, with no
credential: the page, the saved report's presentation as a shared report
shows it, and the report with the run of its newest version, or with the
earlier run the reader names while the author shows past versions. The report
is read as ``GET /v2/reports/{id}`` reads it for nobody, then labelled with
the saved report's name; the owner, the owner's notes and saved-reform IDs
are never read out.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

from sqlalchemy.exc import SQLAlchemyError

from policyengine_api.data.v2.models.base import utc_now
from policyengine_api.services.v2.identity.services import (
    resolve_principal_user_for_read_in_session,
)
from policyengine_api.services.v2.published_reports.card_checks.services import (
    require_cards,
)
from policyengine_api.services.v2.published_reports.card_checks.types import PageRun
from policyengine_api.services.v2.published_reports.database_connectors import (
    reads as publication_reads,
)
from policyengine_api.services.v2.published_reports.database_connectors.creates import (
    create_publication,
)
from policyengine_api.services.v2.published_reports.database_connectors.deletes import (
    delete_publication,
)
from policyengine_api.services.v2.published_reports.database_connectors.updates import (
    set_publication_image,
    update_publication,
)
from policyengine_api.services.v2.published_reports.transformations import (
    changed_slug_values,
    image_digest,
    moved_run_values,
    page_image_summary,
    publication_read,
    publication_update_values,
    publication_values,
    publication_versions,
    published_image_file,
    published_image_read,
    published_image_summary,
    published_report_page,
    published_report_read,
    published_run,
    published_saved_report_read,
    run_values,
    shown_runs,
    stored_content,
    version_content,
)
from policyengine_api.services.v2.published_reports.types import (
    PublishedImageFile,
    ShownVersions,
)
from policyengine_api.services.v2.published_reports.validators import (
    PublishedReportStorageError,
    readable_versions,
    require_card_image,
    require_free_slug,
    require_new_run,
    require_publication,
    require_publication_image,
    require_publishable,
    require_published_image,
    require_published_report,
    require_readable_version,
    require_report_row,
    require_succeeded_run,
    require_unpublished,
)
from policyengine_api.services.v2.user_reports.database_connectors.reads import (
    lock_owned_user_report_row,
    read_owned_user_policy_row,
    read_owned_user_report_row,
)
from policyengine_api.services.v2.user_reports.transformations import (
    shared_user_report_read,
)
from policyengine_api.services.v2.user_reports.validators import require_user_report

if TYPE_CHECKING:
    from collections.abc import Iterator
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.data.v2.models import (
        PublishedReport,
        UserReportAssociation,
    )
    from policyengine_api.services.v2.identity.types import AccountPrincipal
    from policyengine_api.services.v2.published_reports.database_session import (
        PublishedReportDatabaseSession,
    )
    from policyengine_api.services.v2.published_reports.types import (
        PublicationCreateInput,
        PublicationRead,
        PublicationUpdateInput,
        PublicationVersionInput,
        PublicationVersionRead,
        PublishedImageRead,
        PublishedImageSummary,
        PublishedImageUpload,
        PublishedReportPage,
        PublishedReportRead,
        PublishedReportReader,
        PublishedRun,
    )


@contextmanager
def _storage_failures() -> Iterator[None]:
    """Raise PublishedReportStorageError for a failed database read."""
    try:
        yield
    except SQLAlchemyError as error:
        msg = "V2 report storage is unavailable"
        raise PublishedReportStorageError(msg) from error


def _owned_user_report(
    session: Session,
    principal: AccountPrincipal,
    *,
    country_id: str,
    user_report_id: UUID,
    lock: bool = False,
) -> UserReportAssociation:
    """Return the principal's saved report in the country, or raise not found.

    With ``lock``, the row stays locked until the transaction ends, as a
    publish needs. A signed-out browser's user is never provisioned: one
    not stored yet owns nothing.
    """
    owner = resolve_principal_user_for_read_in_session(
        session, principal, country_id=country_id
    )
    if owner is None:
        association = None
    else:
        read_saved_report = (
            lock_owned_user_report_row if lock else read_owned_user_report_row
        )
        association = read_saved_report(
            session,
            owner=owner.user_id,
            country_id=country_id,
            association_id=user_report_id,
        )
    return require_user_report(association, association_id=user_report_id)


def _versions(
    session: Session, publication: PublishedReport
) -> list[PublicationVersionRead]:
    """Return the published report's versions, newest first, with their runs.

    The row names every run the page has shown; one read finds the runs that
    still exist. A page's runs are all budget-window runs or all report runs,
    because its report never changes.
    """
    shown = shown_runs(publication)
    run_ids = [run.run_id for run in shown]
    if publication.budget_window_run_id is not None:
        return publication_versions(
            shown,
            publication_reads.read_window_first_years(
                session, budget_window_run_ids=run_ids
            ),
        )
    return publication_versions(
        shown, publication_reads.read_report_runs(session, run_ids=run_ids)
    )


def _page(
    session: Session, publication: PublishedReport, *, country_id: str
) -> PublicationRead:
    """Return the published report with its versions, as read now."""
    return publication_read(
        publication,
        country_id=country_id,
        versions=_versions(session, publication),
    )


def _require_free_slug(session: Session, *, user_report_id: UUID, slug: str) -> None:
    """Raise PublicationSlugTakenError when another page has or had the slug."""
    require_free_slug(
        publication_reads.read_slug_owner(session, slug=slug),
        user_report_id=user_report_id,
        slug=slug,
    )


def _succeeded_run(session: Session, *, report_id: UUID, run_id: UUID) -> PublishedRun:
    """Return the report's succeeded run ``run_id``, as a version names it.

    A budget window's runs are its budget-window runs; any other report's,
    its own report runs. Raise PublicationRunNotFoundError when the report
    has no such run, and PublicationRunNotSucceededError unless it has
    succeeded.
    """
    report_type = require_report_row(
        publication_reads.read_report_row(session, report_id=report_id),
        report_id=report_id,
    ).type
    read_status = (
        publication_reads.read_budget_window_run_status
        if report_type == "budget_window"
        else publication_reads.read_report_run_status
    )
    require_succeeded_run(
        read_status(session, report_id=report_id, run_id=run_id),
        report_id=report_id,
        run_id=run_id,
    )
    return published_run(report_type, run_id)


class V2PublishedReportService:
    """Publish the owner's saved reports, and read published reports publicly."""

    def __init__(
        self,
        database_session: PublishedReportDatabaseSession,
        *,
        reports: PublishedReportReader,
    ) -> None:
        """Open sessions through ``database_session``; read reports through ``reports``.

        ``reports`` reads a report with one of its runs, as the report
        service does for ``GET /v2/reports/{id}``.
        """
        self._database_session = database_session
        self._reports = reports

    def _owned_publication(
        self,
        session: Session,
        principal: AccountPrincipal,
        *,
        country_id: str,
        user_report_id: UUID,
        lock: bool = False,
    ) -> tuple[UserReportAssociation, PublishedReport]:
        """Return the principal's saved report and its published report.

        With ``lock``, the published report stays locked until the transaction
        ends, as an edit, a move and a withdrawal need. Raise
        UserReportNotFoundError when the principal has no such saved report in
        the country, and PublicationNotFoundError when it isn't published.
        """
        association = _owned_user_report(
            session, principal, country_id=country_id, user_report_id=user_report_id
        )
        read_page = (
            publication_reads.lock_publication_row
            if lock
            else publication_reads.read_publication_row
        )
        publication = require_publication(
            read_page(session, user_report_id=user_report_id),
            user_report_id=user_report_id,
        )
        return association, publication

    def publish_report(
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        user_report_id: UUID,
        publication_input: PublicationCreateInput,
    ) -> PublicationRead:
        """Publish the principal's saved report at a slug, showing the run it names.

        Raise UserReportNotFoundError when the principal has no such saved
        report in the country, UnpublishableUserReportError when it names
        only a v1 report output or has no name, PublicationExistsError when
        it is published already, PublicationRunNotFoundError when the run
        isn't one of its report's runs, PublicationRunNotSucceededError
        unless the run has succeeded, what ``require_cards`` raises for a
        card's household or chart, and PublicationSlugTakenError when
        another published report has or had the slug.
        """
        with self._database_session.transaction() as session:
            association = _owned_user_report(
                session,
                principal,
                country_id=country_id,
                user_report_id=user_report_id,
                lock=True,
            )
            report_id = require_publishable(association)
            require_unpublished(
                publication_reads.read_publication_row(
                    session, user_report_id=user_report_id
                ),
                user_report_id=user_report_id,
            )
            run = _succeeded_run(
                session, report_id=report_id, run_id=publication_input.run_id
            )
            require_cards(
                session,
                PageRun(
                    user_report_id=user_report_id,
                    report_id=report_id,
                    run_id=publication_input.run_id,
                ),
                content=publication_input.content,
            )
            _require_free_slug(
                session, user_report_id=user_report_id, slug=publication_input.slug
            )
            published_at = utc_now()
            publication = create_publication(
                session,
                user_report_id=user_report_id,
                report_id=report_id,
                values={
                    **publication_values(publication_input),
                    **run_values(run, published_at=published_at),
                },
                published_at=published_at,
            )
            return _page(session, publication, country_id=country_id)

    def get_publication(
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        user_report_id: UUID,
    ) -> PublicationRead:
        """Return the principal's published report with every version, newest first.

        Raise UserReportNotFoundError when the principal has no such saved
        report in the country, and PublicationNotFoundError when it isn't
        published.
        """
        with self._database_session.transaction() as session:
            _association, publication = self._owned_publication(
                session,
                principal,
                country_id=country_id,
                user_report_id=user_report_id,
            )
            return _page(session, publication, country_id=country_id)

    def update_publication(
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        user_report_id: UUID,
        publication_input: PublicationUpdateInput,
    ) -> PublicationRead:
        """Set the fields the edit sends on the principal's published report.

        A slug other than its current one keeps that one as an earlier slug,
        and ``image_credit`` sent as null removes the card image's credit.
        The content sent sets the household runs and charts of the version
        the page shows now; earlier versions keep theirs.
        Raise UserReportNotFoundError when the principal has no such saved
        report in the country, PublicationNotFoundError when it isn't
        published, what ``require_cards`` raises for a card's household or
        chart, and PublicationSlugTakenError when another published report
        has or had the slug.
        """
        with self._database_session.transaction() as session:
            _association, publication = self._owned_publication(
                session,
                principal,
                country_id=country_id,
                user_report_id=user_report_id,
                lock=True,
            )
            if publication_input.content is not None:
                current_run, *_earlier_runs = shown_runs(publication)
                require_cards(
                    session,
                    PageRun(
                        user_report_id=user_report_id,
                        report_id=publication.report_id,
                        run_id=current_run.run_id,
                    ),
                    content=publication_input.content,
                    stored=stored_content(publication.content),
                )
            values = publication_update_values(publication_input)
            slug = publication_input.slug
            if slug is not None and slug != publication.slug:
                _require_free_slug(session, user_report_id=user_report_id, slug=slug)
                values |= changed_slug_values(publication, slug)
            update_publication(
                session, publication, values=values, updated_at=utc_now()
            )
            return _page(session, publication, country_id=country_id)

    def add_publication_version(
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        user_report_id: UUID,
        version_input: PublicationVersionInput,
    ) -> PublicationRead:
        """Move the principal's published report to another run, as its new version.

        The content sent replaces the page's in the same transaction; without
        it, the page keeps its content, which must suit the new run too.
        Raise UserReportNotFoundError when the principal has no such saved
        report in the country, PublicationNotFoundError when it isn't
        published, PublicationRunAlreadyShownError when the page shows or has
        shown the run, PublicationRunNotFoundError when the run isn't one of its
        report's runs, PublicationRunNotSucceededError unless the run has
        succeeded, and what ``require_cards`` raises for the household or
        chart of a card the new version would show.
        """
        with self._database_session.transaction() as session:
            _association, publication = self._owned_publication(
                session,
                principal,
                country_id=country_id,
                user_report_id=user_report_id,
                lock=True,
            )
            require_new_run(shown_runs(publication), run_id=version_input.run_id)
            run = _succeeded_run(
                session,
                report_id=publication.report_id,
                run_id=version_input.run_id,
            )
            stored = stored_content(publication.content)
            require_cards(
                session,
                PageRun(
                    user_report_id=user_report_id,
                    report_id=publication.report_id,
                    run_id=version_input.run_id,
                ),
                content=(
                    stored if version_input.content is None else version_input.content
                ),
                stored=stored,
            )
            moved_at = utc_now()
            update_publication(
                session,
                publication,
                values=moved_run_values(
                    publication, run, content=version_input.content, moved_at=moved_at
                ),
                updated_at=moved_at,
            )
            return _page(session, publication, country_id=country_id)

    def withdraw_publication(
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        user_report_id: UUID,
    ) -> None:
        """Delete the principal's published report: its slugs, versions and card image.

        Raise UserReportNotFoundError when the principal has no such saved
        report in the country, and PublicationNotFoundError when it isn't
        published.
        """
        with self._database_session.transaction() as session:
            _association, publication = self._owned_publication(
                session,
                principal,
                country_id=country_id,
                user_report_id=user_report_id,
                lock=True,
            )
            delete_publication(session, publication)

    def put_publication_image(
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        user_report_id: UUID,
        image: PublishedImageUpload,
    ) -> PublishedImageRead:
        """Store the card image of the principal's published report, replacing any.

        Raise UserReportNotFoundError when the principal has no such saved
        report in the country, PublicationNotFoundError when it isn't
        published, PublishedImageTooLargeError above 1 MiB, and
        UnsupportedPublishedImageError unless the image is a PNG, JPEG or
        WebP image of the type its upload declares.
        """
        with self._database_session.transaction() as session:
            _association, publication = self._owned_publication(
                session,
                principal,
                country_id=country_id,
                user_report_id=user_report_id,
                lock=True,
            )
            checked = PublishedImageFile(
                media_type=require_card_image(image),
                sha256=image_digest(image.data),
                data=image.data,
            )
            stored_at = utc_now()
            set_publication_image(
                session,
                user_report_id=publication.user_report_id,
                image=checked,
                updated_at=stored_at,
            )
            return published_image_read(checked, updated_at=stored_at)

    def remove_publication_image(
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        user_report_id: UUID,
    ) -> None:
        """Remove the card image of the principal's published report.

        Raise UserReportNotFoundError when the principal has no such saved
        report in the country, PublicationNotFoundError when it isn't
        published, and PublicationImageNotFoundError when it has no card
        image.
        """
        with self._database_session.transaction() as session:
            _association, publication = self._owned_publication(
                session,
                principal,
                country_id=country_id,
                user_report_id=user_report_id,
                lock=True,
            )
            require_publication_image(
                page_image_summary(
                    publication.image_media_type, publication.image_sha256
                ),
                user_report_id=user_report_id,
            )
            set_publication_image(
                session,
                user_report_id=user_report_id,
                image=None,
                updated_at=utc_now(),
            )

    def list_published_reports(
        self, *, country_id: str, slug: str | None = None, offset: int, limit: int
    ) -> PublishedReportPage:
        """Return a page of the country's published reports as listing cards.

        Anyone reads it, with no credential: newest report data first, each
        card's slug, title, summary, authors, tags, report data date and card
        image, and nothing of the owner's. With ``slug``, it holds only the
        country's page that has or had that slug, with its current one. Raise
        PublishedReportStorageError when the database can't be read.
        """
        with _storage_failures(), self._database_session.read() as session:
            rows = publication_reads.read_published_report_card_rows(
                session,
                country_id=country_id,
                slug=slug,
                offset=offset,
                limit=limit + 1,
            )
        return published_report_page(
            rows, country_id=country_id, offset=offset, limit=limit
        )

    def get_published_report_image_summary(
        self, *, country_id: str, user_report_id: UUID
    ) -> PublishedImageSummary:
        """Return a published report's card image type and SHA-256, for anyone.

        The image's bytes aren't read, so a reader who holds the image can be
        told so cheaply. Raise PublishedImageNotFoundError when the country
        has no such published report, or it has no card image, and
        PublishedReportStorageError when the database can't be read.
        """
        with _storage_failures(), self._database_session.read() as session:
            stored = require_published_image(
                publication_reads.read_published_image_summary(
                    session, country_id=country_id, user_report_id=user_report_id
                ),
                user_report_id=user_report_id,
                country_id=country_id,
            )
        return published_image_summary(stored)

    def get_published_report_image(
        self, *, country_id: str, user_report_id: UUID
    ) -> PublishedImageFile:
        """Return a published report's card image as anyone reads it.

        Raise PublishedImageNotFoundError when the country has no such
        published report, or it has no card image, and
        PublishedReportStorageError when the database can't be read.
        """
        with _storage_failures(), self._database_session.read() as session:
            return published_image_file(
                require_published_image(
                    publication_reads.read_published_image_row(
                        session, country_id=country_id, user_report_id=user_report_id
                    ),
                    user_report_id=user_report_id,
                    country_id=country_id,
                )
            )

    def get_published_report(
        self,
        *,
        country_id: str,
        user_report_id: UUID,
        run_id: UUID | None = None,
    ) -> PublishedReportRead:
        """Return a published report as anyone reads it, with no credential.

        Its run is its newest version's, or ``run_id``, an earlier version's, while the
        author shows past versions, and its content is that version's
        (``version_content``). Raise PublishedReportNotFoundError when the country
        has no such published report, PublishedVersionNotFoundError when no version a
        reader may open has the run ``run_id``, and PublishedReportStorageError when the
        database can't be read; reading the report raises what the report service's read
        raises.
        """
        with _storage_failures(), self._database_session.read() as session:
            publication, association = require_published_report(
                publication_reads.read_published_report_rows(
                    session, country_id=country_id, user_report_id=user_report_id
                ),
                user_report_id=user_report_id,
                country_id=country_id,
            )
            page = _page(session, publication, country_id=country_id)
            readable = readable_versions(
                page.versions, show_past_versions=page.show_past_versions
            )
            version = require_readable_version(readable, run_id=run_id)
            shown = ShownVersions(
                version=version,
                content=version_content(publication, run_id=version.run_id),
                readable=readable,
            )
            baseline_user_policy_id = association.baseline_user_policy_id
            saved_report = published_saved_report_read(
                shared_user_report_read(
                    association,
                    baseline_reform=(
                        None
                        # A team report links to no user-policy association.
                        if baseline_user_policy_id is None
                        or association.user_id is None
                        else read_owned_user_policy_row(
                            session,
                            user_id=association.user_id,
                            country_id=country_id,
                            user_policy_id=baseline_user_policy_id,
                        )
                    ),
                )
            )
            title = association.name
            report_id = publication.report_id
        report = self._reports.get_report(
            country_id=country_id,
            report_id=report_id,
            run_id=version.run_id,
            requester=None,
        )
        return published_report_read(
            page,
            title=title,
            saved_report=saved_report,
            shown=shown,
            report=report,
        )
