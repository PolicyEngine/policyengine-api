"""Database reads for the user-report household links and the rows they name."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlmodel import col, select

from policyengine_api.data.v2.models import (
    Household,
    HouseholdRunVariables,
    Report,
    ReportRun,
    Simulation,
    UserHouseholdAssociation,
    UserReportAssociation,
    UserReportUserHousehold,
)
from policyengine_api.services.v2.user_report_households.types import (
    LinkedReport,
    ReportSide,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from uuid import UUID

    from sqlmodel import Session


def _report_side(session: Session, simulation_id: UUID | None) -> ReportSide | None:
    """Return a simulation's policy and dynamic, or None when there is none."""
    simulation = (
        None if simulation_id is None else session.get(Simulation, simulation_id)
    )
    if simulation is None:
        return None
    return ReportSide(policy_id=simulation.policy_id, dynamic_id=simulation.dynamic_id)


def read_linked_report(session: Session, *, report_id: UUID) -> LinkedReport | None:
    """Return the report with its two simulations' policies and dynamics, or None."""
    report = session.get(Report, report_id)
    if report is None:
        return None
    return LinkedReport(
        id=report.id,
        report_type=str(report.type),
        year=report.year,
        budget_window_size=report.budget_window_size,
        baseline=_report_side(session, report.baseline_simulation_id),
        reform=_report_side(session, report.reform_simulation_id),
    )


def read_household(session: Session, *, household_id: UUID) -> Household | None:
    """Return the stored household, or None."""
    return session.get(Household, household_id)


def lock_owned_user_household_row(
    session: Session,
    *,
    user_id: UUID,
    country_id: str,
    association_id: UUID,
) -> UserHouseholdAssociation | None:
    """Return the user's user-household association, locked (FOR SHARE), or None.

    The lock holds until the transaction ends, so the association can't be
    changed to name another household, or moved to another user, before a
    link to it commits.
    """
    return session.exec(
        select(UserHouseholdAssociation)
        .where(
            col(UserHouseholdAssociation.id) == association_id,
            col(UserHouseholdAssociation.country_id) == country_id,
            col(UserHouseholdAssociation.user_id) == user_id,
        )
        .with_for_update(read=True)
    ).one_or_none()


def read_link_row(
    session: Session, *, user_report_id: UUID, user_household_id: UUID, year: int
) -> UserReportUserHousehold | None:
    """Return the link of the user-household association for this year, or None."""
    return session.exec(
        select(UserReportUserHousehold).where(
            col(UserReportUserHousehold.user_report_id) == user_report_id,
            col(UserReportUserHousehold.user_household_id) == user_household_id,
            col(UserReportUserHousehold.year) == year,
        )
    ).one_or_none()


def read_link_of_user_report(
    session: Session, *, user_report_id: UUID, link_id: UUID, lock: bool = False
) -> UserReportUserHousehold | None:
    """Return the user-report association's link with this ID, or None.

    The link's foreign key to the association includes its owner and country,
    so a link of the caller's association is the caller's. With ``lock``, the
    row is locked (FOR UPDATE) until the transaction ends.
    """
    statement = select(UserReportUserHousehold).where(
        col(UserReportUserHousehold.id) == link_id,
        col(UserReportUserHousehold.user_report_id) == user_report_id,
    )
    if lock:
        statement = statement.with_for_update()
    return session.exec(statement).one_or_none()


def read_report_household_id(session: Session, *, report_id: UUID) -> UUID | None:
    """Return the household a household report calculates, or None."""
    return session.exec(
        select(col(Report.household_id)).where(col(Report.id) == report_id)
    ).one_or_none()


def read_link_rows(
    session: Session, *, user_report_id: UUID
) -> list[tuple[UserReportUserHousehold, UUID | None]]:
    """Return the association's links in the order they were added.

    Each comes with the household its household report calculates.
    """
    rows = session.exec(
        select(UserReportUserHousehold, col(Report.household_id))
        .join(Report, col(Report.id) == col(UserReportUserHousehold.report_id))
        .where(col(UserReportUserHousehold.user_report_id) == user_report_id)
        .order_by(
            col(UserReportUserHousehold.created_at), col(UserReportUserHousehold.id)
        )
    ).all()
    return [(link, household_id) for link, household_id in rows]


def read_shared_link_rows_with_names(
    session: Session, *, user_report_id: UUID
) -> list[tuple[UserReportUserHousehold, str | None, UUID | None]]:
    """Return the association's links in the order they were added, with names.

    There are none unless its owner shows them at its link
    (``show_households``). The query that reads the links checks that, so a
    link added after the owner hid them isn't returned, whenever the two were
    committed.

    Each comes with its user-household association's name and the household
    its household report calculates, as the credential-free read of the
    user-report association (``GET /v2/shared-reports``) lists them.
    """
    rows = session.exec(
        select(
            UserReportUserHousehold,
            col(UserHouseholdAssociation.name),
            col(Report.household_id),
        )
        .join(
            UserReportAssociation,
            col(UserReportAssociation.id)
            == col(UserReportUserHousehold.user_report_id),
        )
        .join(
            UserHouseholdAssociation,
            col(UserHouseholdAssociation.id)
            == col(UserReportUserHousehold.user_household_id),
        )
        .join(Report, col(Report.id) == col(UserReportUserHousehold.report_id))
        .where(
            col(UserReportUserHousehold.user_report_id) == user_report_id,
            col(UserReportAssociation.show_households),
        )
        .order_by(
            col(UserReportUserHousehold.created_at), col(UserReportUserHousehold.id)
        )
    ).all()
    return [(link, name, household_id) for link, name, household_id in rows]


def read_all_link_rows(
    session: Session, *, user_id: UUID
) -> list[tuple[UserReportUserHousehold, UUID | None]]:
    """Return every link the user owns, in every country, in the order they were added.

    Each comes with the household its household report calculates. The links
    are found through the user's user-report associations, by their indexed
    ``user_id``: a link's ``user_id`` has no index of its own, and its key
    gives it its user-report association's owner.
    """
    rows = session.exec(
        select(UserReportUserHousehold, col(Report.household_id))
        .join(
            UserReportAssociation,
            col(UserReportAssociation.id)
            == col(UserReportUserHousehold.user_report_id),
        )
        .join(Report, col(Report.id) == col(UserReportUserHousehold.report_id))
        .where(col(UserReportAssociation.user_id) == user_id)
        .order_by(
            col(UserReportUserHousehold.created_at), col(UserReportUserHousehold.id)
        )
    ).all()
    return [(link, household_id) for link, household_id in rows]


def read_household_report_run_variables(
    session: Session, *, report_run_id: UUID
) -> list[str] | None:
    """Return the variables a household report run calculated, or None for every one.

    They are the ones recorded for the run's baseline simulation run
    (``household_run_variables``); a run with none recorded calculated every
    variable.
    """
    return session.exec(
        select(col(HouseholdRunVariables.variables))
        .join(
            ReportRun,
            col(ReportRun.baseline_simulation_run_id)
            == col(HouseholdRunVariables.simulation_run_id),
        )
        .where(col(ReportRun.id) == report_run_id)
    ).one_or_none()


def read_links_of_user_report(
    session: Session, *, user_report_id: UUID, lock: bool = False
) -> list[UserReportUserHousehold]:
    """Return the user-report association's links, in ID order.

    With ``lock``, the rows are locked (FOR UPDATE) until the transaction
    ends, in that order.
    """
    statement = (
        select(UserReportUserHousehold)
        .where(col(UserReportUserHousehold.user_report_id) == user_report_id)
        .order_by(col(UserReportUserHousehold.id))
    )
    if lock:
        statement = statement.with_for_update()
    return list(session.exec(statement).all())


def read_links_of_user_household(
    session: Session, *, user_household_id: UUID, lock: bool = False
) -> list[UserReportUserHousehold]:
    """Return the user-household association's links, in ID order.

    With ``lock``, the rows are locked (FOR UPDATE) until the transaction
    ends, in that order.
    """
    statement = (
        select(UserReportUserHousehold)
        .where(col(UserReportUserHousehold.user_household_id) == user_household_id)
        .order_by(col(UserReportUserHousehold.id))
    )
    if lock:
        statement = statement.with_for_update()
    return list(session.exec(statement).all())


def read_named_reports(
    session: Session, *, user_report_ids: Collection[UUID]
) -> dict[UUID, UUID | None]:
    """Return the report each user-report association names.

    None stands for an association naming only an API v1 report.
    """
    rows = session.exec(
        select(
            col(UserReportAssociation.id), col(UserReportAssociation.report_id)
        ).where(col(UserReportAssociation.id).in_(list(user_report_ids)))
    ).all()
    return dict(rows)


def lock_user_household_rows(
    session: Session,
    *,
    user_id: UUID,
    country_id: str,
    association_ids: Sequence[UUID],
) -> list[UserHouseholdAssociation]:
    """Return the user's user-household associations, locked (FOR SHARE) in ID order.

    The locks hold until the transaction ends, so none of them can be
    changed to name another household, or moved to another user, meanwhile.
    """
    return list(
        session.exec(
            select(UserHouseholdAssociation)
            .where(
                col(UserHouseholdAssociation.id).in_(list(association_ids)),
                col(UserHouseholdAssociation.country_id) == country_id,
                col(UserHouseholdAssociation.user_id) == user_id,
            )
            .order_by(col(UserHouseholdAssociation.id))
            .with_for_update(read=True)
        ).all()
    )


def lock_user_report_rows(
    session: Session,
    *,
    user_id: UUID,
    country_id: str,
    association_ids: Sequence[UUID],
) -> list[UserReportAssociation]:
    """Return the user's user-report associations, locked (FOR SHARE) in ID order.

    The locks hold until the transaction ends, so none of them can be
    changed to name another report, or moved to another user, meanwhile.
    """
    return list(
        session.exec(
            select(UserReportAssociation)
            .where(
                col(UserReportAssociation.id).in_(list(association_ids)),
                col(UserReportAssociation.country_id) == country_id,
                col(UserReportAssociation.user_id) == user_id,
            )
            .order_by(col(UserReportAssociation.id))
            .with_for_update(read=True)
        ).all()
    )
