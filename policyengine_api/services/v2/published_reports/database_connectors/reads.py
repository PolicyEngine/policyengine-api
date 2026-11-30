"""Database reads for published reports and the runs they show."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlmodel import Session, col

from policyengine_api.data.v2.models import (
    BudgetWindowRun,
    PublishedReport,
    PublishedReportImage,
    PublishedReportVersion,
    Report,
    ReportRun,
    UserReportAssociation,
)
from policyengine_api.services.v2.published_reports.types import (
    PublishedImageSummaryRow,
    PublishedReportCardRow,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

    from policyengine_api.data.v2.models import ReportRunStatus


def read_publication_row(
    session: Session, *, user_report_id: UUID
) -> PublishedReport | None:
    """Return the saved report's published report, or None."""
    return session.get(PublishedReport, user_report_id)


def lock_publication_row(
    session: Session, *, user_report_id: UUID
) -> PublishedReport | None:
    """Return the saved report's published report, locked until the transaction ends.

    An edit, a move, a withdrawal and a card image's upload and removal each
    lock it, so none of them changes a page another has just withdrawn.
    """
    return session.scalar(
        select(PublishedReport)
        .where(col(PublishedReport.user_report_id) == user_report_id)
        .with_for_update()
    )


def read_published_report_rows(
    session: Session, *, country_id: str, user_report_id: UUID
) -> tuple[PublishedReport, UserReportAssociation] | None:
    """Return a published report of the country with its saved report, or None."""
    row = session.execute(
        select(PublishedReport, UserReportAssociation)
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


def read_publication_version_rows(
    session: Session, *, user_report_id: UUID
) -> list[tuple[PublishedReportVersion, ReportRun | None]]:
    """Return the published report's versions, newest first, each with its run.

    A version of an economy or household report comes with its report run;
    a budget window's comes with None, for ``read_window_first_years``.
    """
    rows = session.execute(
        select(PublishedReportVersion, ReportRun)
        .outerjoin(
            ReportRun,
            col(ReportRun.id) == col(PublishedReportVersion.report_run_id),
        )
        .where(col(PublishedReportVersion.user_report_id) == user_report_id)
        .order_by(
            col(PublishedReportVersion.created_at).desc(),
            col(PublishedReportVersion.id).desc(),
        )
    ).all()
    return [(row[0], row[1]) for row in rows]


def read_window_first_years(
    session: Session, *, budget_window_run_ids: Sequence[UUID]
) -> dict[UUID, ReportRun]:
    """Return each budget-window run's first year's report run, by window run.

    The simulation service creates every year of a window run on one set of
    versions, so its first year's are the window run's. A window run with no
    year is left out.
    """
    if not budget_window_run_ids:
        return {}
    years = session.scalars(
        select(ReportRun)
        .where(col(ReportRun.budget_window_run_id).in_(budget_window_run_ids))
        .order_by(col(ReportRun.budget_window_run_id), col(ReportRun.year))
    ).all()
    first_years: dict[UUID, ReportRun] = {}
    for year in years:
        if year.budget_window_run_id is not None:
            first_years.setdefault(year.budget_window_run_id, year)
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


def read_publication_image_summary(
    session: Session, *, user_report_id: UUID
) -> PublishedImageSummaryRow | None:
    """Return the published report's card image type and SHA-256, or None.

    The image's bytes aren't read.
    """
    row = session.execute(
        select(
            col(PublishedReportImage.media_type), col(PublishedReportImage.sha256)
        ).where(col(PublishedReportImage.user_report_id) == user_report_id)
    ).one_or_none()
    return None if row is None else PublishedImageSummaryRow(row[0], row[1])


def read_published_image_summary(
    session: Session, *, country_id: str, user_report_id: UUID
) -> PublishedImageSummaryRow | None:
    """Return a published report of the country's card image type and SHA-256.

    None when there is no such published report, or it has no card image.
    The image's bytes aren't read.
    """
    row = session.execute(
        select(col(PublishedReportImage.media_type), col(PublishedReportImage.sha256))
        .join(
            PublishedReport,
            col(PublishedReport.user_report_id)
            == col(PublishedReportImage.user_report_id),
        )
        .join(
            UserReportAssociation,
            col(UserReportAssociation.id) == col(PublishedReport.user_report_id),
        )
        .where(
            col(PublishedReportImage.user_report_id) == user_report_id,
            col(UserReportAssociation.country_id) == country_id,
        )
    ).one_or_none()
    return None if row is None else PublishedImageSummaryRow(row[0], row[1])


def read_published_image_row(
    session: Session, *, country_id: str, user_report_id: UUID
) -> PublishedReportImage | None:
    """Return the card image of a published report of the country, or None."""
    return session.scalar(
        select(PublishedReportImage)
        .join(
            PublishedReport,
            col(PublishedReport.user_report_id)
            == col(PublishedReportImage.user_report_id),
        )
        .join(
            UserReportAssociation,
            col(UserReportAssociation.id) == col(PublishedReport.user_report_id),
        )
        .where(
            col(PublishedReportImage.user_report_id) == user_report_id,
            col(UserReportAssociation.country_id) == country_id,
        )
    )


def read_published_report_card_rows(
    session: Session, *, country_id: str, offset: int, limit: int
) -> list[PublishedReportCardRow]:
    """Return a page of the country's published reports as listing cards.

    The newest report data comes first: each page's newest version's
    ``created_at``, then its ID, so pages with the same date keep one order.
    Each card's columns are read, never a page's content or its image's
    bytes. ``limit`` cards at most.
    """
    newest_versions = (
        select(
            col(PublishedReportVersion.user_report_id).label("user_report_id"),
            func.max(col(PublishedReportVersion.created_at)).label(
                "report_data_last_modified"
            ),
        )
        .group_by(col(PublishedReportVersion.user_report_id))
        .subquery()
    )
    rows = session.execute(
        select(
            col(PublishedReport.user_report_id),
            col(UserReportAssociation.name),
            col(PublishedReport.summary),
            col(PublishedReport.author_ids),
            col(PublishedReport.tags),
            newest_versions.c.report_data_last_modified,
            col(PublishedReportImage.media_type),
            col(PublishedReportImage.sha256),
        )
        .join(
            UserReportAssociation,
            col(UserReportAssociation.id) == col(PublishedReport.user_report_id),
        )
        .join(
            newest_versions,
            newest_versions.c.user_report_id == col(PublishedReport.user_report_id),
        )
        .outerjoin(
            PublishedReportImage,
            col(PublishedReportImage.user_report_id)
            == col(PublishedReport.user_report_id),
        )
        .where(col(UserReportAssociation.country_id) == country_id)
        .order_by(
            newest_versions.c.report_data_last_modified.desc(),
            col(PublishedReport.user_report_id).desc(),
        )
        .offset(offset)
        .limit(limit)
    ).all()
    return [
        PublishedReportCardRow(
            user_report_id=row[0],
            title=row[1],
            summary=row[2],
            author_ids=list(row[3]),
            tags=list(row[4]),
            report_data_last_modified=row[5],
            image_media_type=row[6],
            image_sha256=row[7],
        )
        for row in rows
    ]
