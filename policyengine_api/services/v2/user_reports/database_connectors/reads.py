"""Database reads for v2 user-report associations."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import and_, or_
from sqlmodel import Session, col, select

from policyengine_api.data.v2.models import (
    BudgetWindowRun,
    Report,
    ReportRun,
    UserHouseholdAssociation,
    UserPolicy,
    UserReportAssociation,
    UserReportUserHousehold,
)
from policyengine_api.services.v2.identity.types import TeamReportPrincipal
from policyengine_api.services.v2.user_reports.types import NamedReport

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy import ColumnElement

    from policyengine_api.services.v2.identity.types import UserReportOwner
    from policyengine_api.services.v2.user_reports.types import UserReportListing


def _owned_by(owner: UserReportOwner) -> ColumnElement[bool]:
    """Select the user's associations, or the team reports the server created."""
    if isinstance(owner, TeamReportPrincipal):
        return and_(
            col(UserReportAssociation.user_id).is_(None),
            col(UserReportAssociation.created_by_client_id) == owner.client_id,
        )
    return col(UserReportAssociation.user_id) == owner


def read_owned_user_report_row(
    session: Session,
    *,
    owner: UserReportOwner,
    country_id: str,
    association_id: UUID,
) -> UserReportAssociation | None:
    """Return the owner's association with this id in this country, or None.

    For a team-report principal, the owner is the server that created the
    team report.
    """
    return session.exec(
        select(UserReportAssociation).where(
            UserReportAssociation.id == association_id,
            UserReportAssociation.country_id == country_id,
            _owned_by(owner),
        )
    ).one_or_none()


def lock_owned_user_report_row(
    session: Session,
    *,
    owner: UserReportOwner,
    country_id: str,
    association_id: UUID,
) -> UserReportAssociation | None:
    """Return the owner's association, locked (FOR UPDATE) until the transaction ends.

    A publish locks the same row, so an edit and a publish of one saved
    report run one after the other. For a team-report principal, the owner
    is the server that created the team report.
    """
    return session.exec(
        select(UserReportAssociation)
        .where(
            UserReportAssociation.id == association_id,
            UserReportAssociation.country_id == country_id,
            _owned_by(owner),
        )
        .with_for_update()
    ).one_or_none()


def read_user_report_row(
    session: Session,
    *,
    country_id: str,
    association_id: UUID,
) -> UserReportAssociation | None:
    """Read a row whoever owns it: a saved report's ID is its shareable link."""
    return session.exec(
        select(UserReportAssociation).where(
            UserReportAssociation.id == association_id,
            UserReportAssociation.country_id == country_id,
        )
    ).one_or_none()


def lock_copy_source_row(
    session: Session,
    *,
    country_id: str,
    association_id: UUID,
) -> UserReportAssociation | None:
    """Read the association a copy is made from, whoever owns it, or None.

    It is locked (FOR SHARE) until the transaction ends, so it is neither
    deleted nor repointed to another report before the copy naming it is
    stored.
    """
    return session.exec(
        select(UserReportAssociation)
        .where(
            UserReportAssociation.id == association_id,
            UserReportAssociation.country_id == country_id,
        )
        .with_for_update(read=True)
    ).one_or_none()


def _includes_user_household(
    listing: UserReportListing, user_household_id: UUID
) -> ColumnElement[bool]:
    """Select the associations that include the user's user-household association.

    A user-report association includes it when one of its
    ``user_report_user_households`` rows names it (a society-wide report the
    household was added to), or when it names a household report of the
    user-household association's household (``reports.household_id``, which
    ``ck_reports_type`` requires exactly for household reports). Both
    conditions name the listing's user, so another user's user-household
    association, or an unknown ID, matches nothing. The household report is
    read through the user-report association's own ``report_id``.
    """
    linked_user_reports = select(UserReportUserHousehold.user_report_id).where(
        UserReportUserHousehold.user_household_id == user_household_id,
        UserReportUserHousehold.user_id == listing.user_id,
    )
    saved_household_id = (
        select(UserHouseholdAssociation.household_id)
        .where(
            UserHouseholdAssociation.id == user_household_id,
            UserHouseholdAssociation.user_id == listing.user_id,
            UserHouseholdAssociation.country_id == listing.country_id,
        )
        .scalar_subquery()
    )
    names_a_household_report_of_it = (
        select(Report.id)
        .where(
            Report.id == UserReportAssociation.report_id,
            Report.type == "household",
            Report.household_id == saved_household_id,
        )
        .exists()
    )
    return or_(
        col(UserReportAssociation.id).in_(linked_user_reports),
        names_a_household_report_of_it,
    )


def read_user_report_rows(
    session: Session,
    listing: UserReportListing,
) -> list[UserReportAssociation]:
    """Return up to ``limit + 1`` of a user's associations in creation order.

    With the listing's ``legacy_report_id``, only associations to that v1 report
    output are returned; with its ``user_household_id``, only those that
    include that user-household association of the user's. The extra row lets
    the caller report whether another page exists.
    """
    statement = select(UserReportAssociation).where(
        UserReportAssociation.country_id == listing.country_id,
        UserReportAssociation.user_id == listing.user_id,
    )
    if listing.legacy_report_id is not None:
        statement = statement.where(
            UserReportAssociation.legacy_report_id == listing.legacy_report_id
        )
    if listing.user_household_id is not None:
        statement = statement.where(
            _includes_user_household(listing, listing.user_household_id)
        )
    return list(
        session.exec(
            statement.order_by(
                col(UserReportAssociation.created_at),
                col(UserReportAssociation.id),
            )
            .offset(listing.offset)
            .limit(listing.limit + 1)
        ).all()
    )


def read_all_user_report_rows(
    session: Session, *, user_id: UUID
) -> list[UserReportAssociation]:
    """Return every association the user owns, in every country, in creation order."""
    return list(
        session.exec(
            select(UserReportAssociation)
            .where(UserReportAssociation.user_id == user_id)
            .order_by(
                col(UserReportAssociation.created_at),
                col(UserReportAssociation.id),
            )
        ).all()
    )


def read_owned_user_policy_row(
    session: Session,
    *,
    user_id: UUID,
    country_id: str,
    user_policy_id: UUID,
) -> UserPolicy | None:
    """Return the user's saved policy with this id in this country, or None."""
    return session.exec(
        select(UserPolicy).where(
            UserPolicy.id == user_policy_id,
            UserPolicy.user_id == user_id,
            UserPolicy.country_id == country_id,
        )
    ).one_or_none()


def read_owned_user_policy_exists(
    session: Session,
    *,
    user_id: UUID,
    country_id: str,
    user_policy_id: UUID,
) -> bool:
    """Return whether the user has a saved policy with this id in this country."""
    return (
        session.exec(
            select(UserPolicy.id).where(
                UserPolicy.id == user_policy_id,
                UserPolicy.user_id == user_id,
                UserPolicy.country_id == country_id,
            )
        ).one_or_none()
        is not None
    )


def read_named_report(
    session: Session, *, country_id: str, report_id: UUID
) -> NamedReport | None:
    """Return the country's report's type and budget window, or None if it has none."""
    row = session.exec(
        select(col(Report.type), col(Report.budget_window_size)).where(
            Report.id == report_id, Report.country == country_id
        )
    ).one_or_none()
    if row is None:
        return None
    report_type, budget_window_size = row
    return NamedReport(
        id=report_id, type=report_type, budget_window_size=budget_window_size
    )


def read_run_of_report_exists(
    session: Session, *, report_id: UUID, run_id: UUID, budget_window: bool
) -> bool:
    """Return whether ``run_id`` is a run of the report.

    A budget window's runs are its budget-window runs (``budget_window``);
    any other report's are its report runs.
    """
    if budget_window:
        found = session.exec(
            select(BudgetWindowRun.id).where(
                BudgetWindowRun.id == run_id, BudgetWindowRun.report_id == report_id
            )
        ).one_or_none()
    else:
        found = session.exec(
            select(ReportRun.id).where(
                ReportRun.id == run_id, ReportRun.report_id == report_id
            )
        ).one_or_none()
    return found is not None
