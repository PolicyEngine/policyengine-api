"""Database reads for published reports and the runs they show."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Text, cast, inspect, or_, select
from sqlalchemy.orm import defer
from sqlmodel import Session, col

from policyengine_api.data.v2.models import (
    BudgetWindowRun,
    HouseholdRunCalculation,
    PublishedReport,
    Report,
    ReportRun,
    UserReportAssociation,
    UserReportUserHousehold,
)
from policyengine_api.services.v2.published_reports.types import (
    CardCalculationRow,
    PublishedImageRow,
    PublishedImageSummaryRow,
    PublishedReportCardRow,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

    from sqlalchemy import Select
    from sqlalchemy.orm.interfaces import LoaderOption

    from policyengine_api.data.v2.models import ReportRunStatus


def _without_image_data() -> LoaderOption:
    """Leave the card image's bytes, up to 1 MiB, out of a read of a page's row.

    Code that then asks the row for them fails instead of reading them.
    """
    image_data = inspect(PublishedReport).attrs["image_data"].class_attribute
    return defer(image_data, raiseload=True)


def read_publication_row(
    session: Session, *, user_report_id: UUID
) -> PublishedReport | None:
    """Return the saved report's published report without its image's bytes, or None."""
    return session.get(PublishedReport, user_report_id, options=[_without_image_data()])


def lock_publication_row(
    session: Session, *, user_report_id: UUID
) -> PublishedReport | None:
    """Return the saved report's published report, locked until the transaction ends.

    An edit, a move, a withdrawal and a card image's upload and removal each
    lock it, so none of them changes a page another has just withdrawn. Its
    image's bytes are left out.
    """
    return session.scalar(
        select(PublishedReport)
        .options(_without_image_data())
        .where(col(PublishedReport.user_report_id) == user_report_id)
        .with_for_update()
    )


def read_published_report_rows(
    session: Session, *, country_id: str, user_report_id: UUID
) -> tuple[PublishedReport, UserReportAssociation] | None:
    """Return a published report of the country with its saved report, or None.

    The page's image's bytes are left out.
    """
    row = session.execute(
        select(PublishedReport, UserReportAssociation)
        .options(_without_image_data())
        .join(
            UserReportAssociation,
            col(UserReportAssociation.id) == col(PublishedReport.user_report_id),
        )
        .where(
            col(PublishedReport.user_report_id) == user_report_id,
            col(UserReportAssociation.country_id) == country_id,
        )
    ).one_or_none()
    return None if row is None else (row[0], row[1])


def _pages_with_slug(slug: str) -> Select[tuple[UUID]]:
    """Select the page that has the slug, before one that had it.

    ``earlier_slugs`` is searched as the text of its JSON list for the slug
    in quotation marks, which is exact: a slug holds only letters, digits and
    hyphens, so no part of another one matches.
    """
    has_slug = col(PublishedReport.slug) == slug
    had_slug = cast(col(PublishedReport.earlier_slugs), Text).contains(f'"{slug}"')
    return (
        select(col(PublishedReport.user_report_id))
        .where(or_(has_slug, had_slug))
        .order_by(has_slug.desc(), col(PublishedReport.user_report_id))
        .limit(1)
    )


def read_slug_owner(session: Session, *, slug: str) -> UUID | None:
    """Return the ID of the published report that has or had the slug, or None.

    Publishing keeps a slug to one page, of either country; were two ever to
    hold it, the one whose current slug it is comes first.
    """
    return session.scalar(_pages_with_slug(slug))


def read_report_runs(
    session: Session, *, run_ids: Sequence[UUID]
) -> dict[UUID, ReportRun]:
    """Return the report runs with these IDs, by ID; one that is gone is left out."""
    runs = session.scalars(select(ReportRun).where(col(ReportRun.id).in_(run_ids)))
    return {run.id: run for run in runs}


def read_window_first_years(
    session: Session, *, budget_window_run_ids: Sequence[UUID]
) -> dict[UUID, ReportRun | None]:
    """Return each budget-window run's first year's report run, by window run.

    The simulation service creates every year of a window run on one set of
    versions, so its first year's are the window run's. A window run with no
    year has None, and one that is gone is left out.
    """
    rows = session.execute(
        select(col(BudgetWindowRun.id), ReportRun)
        .outerjoin(
            ReportRun,
            col(ReportRun.budget_window_run_id) == col(BudgetWindowRun.id),
        )
        .where(col(BudgetWindowRun.id).in_(budget_window_run_ids))
        .order_by(col(BudgetWindowRun.id), col(ReportRun.year))
    ).all()
    first_years: dict[UUID, ReportRun | None] = {}
    for window_run_id, year in rows:
        first_years.setdefault(window_run_id, year)
    return first_years


def read_report_row(session: Session, *, report_id: UUID) -> Report | None:
    """Return the report, or None."""
    return session.get(Report, report_id)


def read_report_run_status(
    session: Session, *, report_id: UUID, run_id: UUID
) -> ReportRunStatus | None:
    """Return the status of the report's own report run, or None.

    A year of a budget-window run is that window run's, not the report's.
    """
    return session.scalar(
        select(col(ReportRun.status)).where(
            col(ReportRun.id) == run_id,
            col(ReportRun.report_id) == report_id,
            col(ReportRun.budget_window_run_id).is_(None),
        )
    )


def read_budget_window_run_status(
    session: Session, *, report_id: UUID, run_id: UUID
) -> ReportRunStatus | None:
    """Return the status of the report's budget-window run, or None."""
    return session.scalar(
        select(col(BudgetWindowRun.status)).where(
            col(BudgetWindowRun.id) == run_id,
            col(BudgetWindowRun.report_id) == report_id,
        )
    )


def read_linked_household_report_ids(
    session: Session, *, user_report_id: UUID
) -> set[UUID]:
    """Return the household reports of the households on the saved report now."""
    return set(
        session.scalars(
            select(col(UserReportUserHousehold.report_id)).where(
                col(UserReportUserHousehold.user_report_id) == user_report_id
            )
        )
    )


def read_card_calculations(
    session: Session, *, calculation_ids: Sequence[UUID]
) -> dict[UUID, CardCalculationRow]:
    """Return the extra calculations with these IDs, by ID; one not stored is left out.

    Their results, which may be large, aren't read.
    """
    rows = session.execute(
        select(
            col(HouseholdRunCalculation.id),
            col(HouseholdRunCalculation.simulation_run_id),
            col(HouseholdRunCalculation.status),
            col(HouseholdRunCalculation.variables),
            col(HouseholdRunCalculation.axes).is_not(None),
        ).where(col(HouseholdRunCalculation.id).in_(calculation_ids))
    )
    return {
        calculation_id: CardCalculationRow(
            simulation_run_id=simulation_run_id,
            status=status,
            variables=variables,
            varies_inputs=varies_inputs,
        )
        for calculation_id, simulation_run_id, status, variables, varies_inputs in rows
    }


def read_published_image_summary(
    session: Session, *, country_id: str, user_report_id: UUID
) -> PublishedImageSummaryRow | None:
    """Return a published report of the country's card image type and SHA-256.

    None when there is no such published report, or it has no card image.
    The image's bytes aren't read.
    """
    row = session.execute(
        select(col(PublishedReport.image_media_type), col(PublishedReport.image_sha256))
        .join(
            UserReportAssociation,
            col(UserReportAssociation.id) == col(PublishedReport.user_report_id),
        )
        .where(
            col(PublishedReport.user_report_id) == user_report_id,
            col(UserReportAssociation.country_id) == country_id,
        )
    ).one_or_none()
    if row is None or row[0] is None or row[1] is None:
        return None
    return PublishedImageSummaryRow(media_type=row[0], sha256=row[1])


def read_published_image_row(
    session: Session, *, country_id: str, user_report_id: UUID
) -> PublishedImageRow | None:
    """Return the card image of a published report of the country, or None.

    The only read of the image's bytes.
    """
    row = session.execute(
        select(
            col(PublishedReport.image_media_type),
            col(PublishedReport.image_sha256),
            col(PublishedReport.image_data),
        )
        .join(
            UserReportAssociation,
            col(UserReportAssociation.id) == col(PublishedReport.user_report_id),
        )
        .where(
            col(PublishedReport.user_report_id) == user_report_id,
            col(UserReportAssociation.country_id) == country_id,
        )
    ).one_or_none()
    if row is None or row[0] is None or row[1] is None or row[2] is None:
        return None
    return PublishedImageRow(media_type=row[0], sha256=row[1], data=row[2])


def read_published_report_card_rows(
    session: Session,
    *,
    country_id: str,
    slug: str | None,
    offset: int,
    limit: int,
) -> list[PublishedReportCardRow]:
    """Return a page of the country's published reports as listing cards.

    With ``slug``, only the one that has or had it, if it is the country's.
    The newest report data comes first: when each page moved to the run it
    shows, then its ID, so pages with the same date keep one order. Each
    card's columns are read, never a page's content or its image's bytes.
    ``limit`` cards at most.
    """
    cards = (
        select(
            col(PublishedReport.user_report_id),
            col(PublishedReport.slug),
            col(UserReportAssociation.name),
            col(PublishedReport.summary),
            col(PublishedReport.author_ids),
            col(PublishedReport.tags),
            col(PublishedReport.run_published_at),
            col(PublishedReport.image_media_type),
            col(PublishedReport.image_sha256),
        )
        .join(
            UserReportAssociation,
            col(UserReportAssociation.id) == col(PublishedReport.user_report_id),
        )
        .where(col(UserReportAssociation.country_id) == country_id)
    )
    if slug is not None:
        # Both select from published_reports: without correlate(None) the
        # subquery would take the outer statement's row, not search the table.
        slug_owner = _pages_with_slug(slug).correlate(None).scalar_subquery()
        cards = cards.where(col(PublishedReport.user_report_id) == slug_owner)
    rows = session.execute(
        cards.order_by(
            col(PublishedReport.run_published_at).desc(),
            col(PublishedReport.user_report_id).desc(),
        )
        .offset(offset)
        .limit(limit)
    ).all()
    return [
        PublishedReportCardRow(
            user_report_id=row[0],
            slug=row[1],
            title=row[2],
            summary=row[3],
            author_ids=list(row[4]),
            tags=list(row[5]),
            report_data_last_modified=row[6],
            image_media_type=row[7],
            image_sha256=row[8],
        )
        for row in rows
    ]
