"""Household links move with the association a PATCH changes.

``PATCH /v2/user-reports/{id}`` naming another report, and ``PATCH
/v2/user-households/{id}`` naming another household, move the
association's links (``user_report_user_households`` rows). Each link comes
to name a new household report and its run: a household report of the
household its current household report calculates, under the new report's
baseline and reform policies and dynamics; or of the new household, or its
copy into the link's year, under the policies and dynamics of the link's
own report. It calculates the variables the link's current run calculated.
A link for a year the new report doesn't calculate moves to that report's
first year, where its household report calculates the household's copy into
that year; the user-household association keeps its own household. When two
links of one user-household association would end in one year, one stays
and the other is deleted.

Both PATCH services move links in three steps, as linking does, so no
transaction stays open while the simulation service works: (1) the PATCH's
own transaction checks the update and reads the links and what their new
household reports take (``read_report_moves``, ``read_household_moves``),
and ends without a change; (2) outside any transaction, the copies are
stored and the household reports created
(``LinkMoveService.create_household_reports``); (3) one transaction locks
the user-household associations, then the user-report associations, then
the links, the order signing in and linking take them in, checks that
nothing the first read found has changed, then applies the PATCH and moves
every link (``move_report_links``, ``move_household_links``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.services.v2.user_report_households.database_connectors import (
    deletes as link_deletes,
)
from policyengine_api.services.v2.user_report_households.database_connectors import (
    reads as link_reads,
)
from policyengine_api.services.v2.user_report_households.database_connectors import (
    updates as link_updates,
)
from policyengine_api.services.v2.user_report_households.household_reports.services import (  # noqa: E501  # a module path can't be split across lines
    create_household_report,
    store_household_copy,
)
from policyengine_api.services.v2.user_report_households.moves.transformations import (
    link_state,
    link_years_under_report,
)
from policyengine_api.services.v2.user_report_households.moves.types import (
    HouseholdInYear,
    HouseholdLinkMoves,
    LinkMove,
    MovedLink,
    ReportLinkMoves,
)
from policyengine_api.services.v2.user_report_households.moves.validators import (
    require_link_move_households,
    require_link_move_reports,
    require_links_unchanged,
    require_report_for_links,
    require_report_years,
    require_user_household_unchanged,
    require_user_report_unchanged,
    require_user_reports_found,
    require_user_reports_unchanged,
)
from policyengine_api.services.v2.user_report_households.transformations import (
    copy_household_into_year,
    needs_copy_into_year,
)
from policyengine_api.services.v2.user_report_households.types import (
    HouseholdContent,
)
from policyengine_api.services.v2.user_report_households.validators import (
    link_household_id,
    require_household,
    require_link_owner,
    require_society_wide_report,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.data.v2.models import (
        UserHouseholdAssociation,
        UserReportAssociation,
        UserReportUserHousehold,
    )
    from policyengine_api.services.v2.identity.types import AccountPrincipal
    from policyengine_api.services.v2.user_report_households.types import (
        HouseholdCopyStore,
        HouseholdReportCreator,
        LinkedReport,
    )
    from policyengine_api.supported_countries import SupportedCountryId


def _household_content(session: Session, household_id: UUID) -> HouseholdContent:
    """Return the stored household's default year and document, or raise."""
    household = require_household(
        link_reads.read_household(session, household_id=household_id),
        household_id=household_id,
    )
    return HouseholdContent(
        default_year=household.default_year,
        household_data=household.household_data,
    )


def _link_move(
    session: Session,
    row: UserReportUserHousehold,
    *,
    year: int,
    household_id: UUID,
    report: LinkedReport,
) -> LinkMove:
    """Return the move of a link, with the variables its current run calculated."""
    return LinkMove(
        link=link_state(row),
        year=year,
        household_id=household_id,
        report=report,
        variables=link_reads.read_household_report_run_variables(
            session, report_run_id=row.current_report_run_id
        ),
    )


def read_report_moves(
    session: Session,
    *,
    user_report: UserReportAssociation,
    report_id: UUID | None,
) -> ReportLinkMoves | None:
    """Step (1) of a user-report association's PATCH naming ``report_id``.

    Return None when the association has no links; the PATCH then changes
    it as it always has. Otherwise return each link's move to a household
    report of the household its current household report calculates, under
    the new report: in the link's year when the new report calculates it,
    else in the new report's first year, with the household's copy into
    that year. A link that would repeat another of the same user-household
    association for one year is dropped instead
    (``link_years_under_report``), and its household isn't copied. Raise
    UserReportHouseholdConflictError when the new report isn't an economy
    report or a budget window, or is only an API v1 report (``report_id``
    None), and HouseholdCopyRefusedError when a household can't be copied
    into the year its link moves to.
    """
    rows = link_reads.read_links_of_user_report(session, user_report_id=user_report.id)
    if not rows:
        return None
    report = require_report_for_links(
        None
        if report_id is None
        else link_reads.read_linked_report(session, report_id=report_id),
        user_report_id=user_report.id,
    )
    links = [link_state(row) for row in rows]
    link_years = link_years_under_report(
        links, report_years=require_report_years(report)
    )
    copies: dict[HouseholdInYear, HouseholdContent] = {}
    moves: list[LinkMove] = []
    for row in rows:
        if row.id not in link_years:
            continue
        year = link_years[row.id]
        household_id = link_household_id(
            link_reads.read_report_household_id(session, report_id=row.report_id),
            report_id=row.report_id,
        )
        if year != row.year:
            content = _household_content(session, household_id)
            if needs_copy_into_year(content, year):
                copies[HouseholdInYear(household_id, year)] = copy_household_into_year(
                    content, year
                )
        moves.append(
            _link_move(
                session, row, year=year, household_id=household_id, report=report
            )
        )
    return ReportLinkMoves(
        user_id=require_link_owner(user_report),
        user_report_id=user_report.id,
        report_id=user_report.report_id,
        user_household_ids=tuple(sorted({row.user_household_id for row in rows})),
        copies=copies,
        moves=tuple(moves),
        dropped=tuple(link for link in links if link.id not in link_years),
    )


def read_household_moves(
    session: Session,
    *,
    user_household: UserHouseholdAssociation,
    household_id: UUID,
) -> HouseholdLinkMoves | None:
    """Step (1) of a user-household association's PATCH naming ``household_id``.

    Return None when the association has no links; the PATCH then changes
    it as it always has. Otherwise return each link's move to a household
    report of the new household, or of its copy into the link's year when
    it needs one, under the link's own report. Raise
    HouseholdCopyRefusedError when the new household can't be copied into
    a link's year.
    """
    rows = link_reads.read_links_of_user_household(
        session, user_household_id=user_household.id
    )
    if not rows:
        return None
    content = _household_content(session, household_id)
    user_report_ids = {row.user_report_id for row in rows}
    named_reports = link_reads.read_named_reports(
        session, user_report_ids=user_report_ids
    )
    require_user_reports_found(named_reports, user_report_ids=user_report_ids)
    reports = {
        user_report_id: require_society_wide_report(
            None
            if report_id is None
            else link_reads.read_linked_report(session, report_id=report_id),
            user_report_id=user_report_id,
        )
        for user_report_id, report_id in named_reports.items()
    }
    copies = {
        HouseholdInYear(household_id, year): copy_household_into_year(content, year)
        for year in sorted({row.year for row in rows})
        if needs_copy_into_year(content, year)
    }
    return HouseholdLinkMoves(
        user_id=user_household.user_id,
        user_household_id=user_household.id,
        household_id=user_household.household_id,
        new_household_id=household_id,
        user_reports=named_reports,
        copies=copies,
        moves=tuple(
            _link_move(
                session,
                row,
                year=row.year,
                household_id=household_id,
                report=reports[row.user_report_id],
            )
            for row in rows
        ),
    )


def lock_report_moves_user_households(
    session: Session, planned: ReportLinkMoves, *, country_id: str
) -> None:
    """Step (3) of a user-report association's move, before that association is locked.

    Lock the links' user-household associations (FOR SHARE), in ID order:
    signing in and linking lock user-household associations before
    user-report associations.
    """
    link_reads.lock_user_household_rows(
        session,
        user_id=planned.user_id,
        country_id=country_id,
        association_ids=planned.user_household_ids,
    )


def _move_links(
    session: Session,
    rows: Sequence[UserReportUserHousehold],
    moved: Sequence[MovedLink],
) -> None:
    """Point each link at the year, household report and run created for it."""
    by_link = {moved_link.link_id: moved_link for moved_link in moved}
    for row in rows:
        moved_link = by_link[row.id]
        link_updates.move_link_row(
            session,
            row,
            year=moved_link.year,
            report_id=moved_link.report_id,
            current_run_id=moved_link.run_id,
        )


def move_report_links(
    session: Session,
    planned: ReportLinkMoves,
    moved: Sequence[MovedLink],
    *,
    user_report: UserReportAssociation,
) -> None:
    """Step (3) of a user-report association's move, once that association is locked.

    Check that it still names the report it named when its links were read,
    lock its links (FOR UPDATE), check they are the ones read then, as they
    were, delete those another link replaces, and move each of the others to
    the household report created for it. Raise
    UserReportHouseholdConflictError, changing nothing, otherwise.
    """
    require_user_report_unchanged(user_report, report_id=planned.report_id)
    rows = link_reads.read_links_of_user_report(
        session, user_report_id=user_report.id, lock=True
    )
    require_links_unchanged(
        rows,
        [*(move.link for move in planned.moves), *planned.dropped],
        association=f"user-report association {user_report.id}",
    )
    dropped_ids = {link.id for link in planned.dropped}
    for row in rows:
        if row.id in dropped_ids:
            link_deletes.delete_link_row(session, row)
    _move_links(session, [row for row in rows if row.id not in dropped_ids], moved)


def move_household_links(
    session: Session,
    planned: HouseholdLinkMoves,
    moved: Sequence[MovedLink],
    *,
    user_household: UserHouseholdAssociation,
) -> None:
    """Step (3) of a user-household association's move, once that association is locked.

    Check that it still names the household it named when its links were
    read; lock the links' user-report associations (FOR SHARE), in ID order,
    and check each still names the report it named then; lock the links (FOR
    UPDATE), check they are the ones read then, as they were, and move each
    to the household report created for it. Raise
    UserReportHouseholdConflictError, changing nothing, otherwise.
    """
    require_user_household_unchanged(planned, user_household=user_household)
    require_user_reports_unchanged(
        link_reads.lock_user_report_rows(
            session,
            user_id=planned.user_id,
            country_id=user_household.country_id,
            association_ids=sorted(planned.user_reports),
        ),
        named_reports=planned.user_reports,
    )
    rows = link_reads.read_links_of_user_household(
        session, user_household_id=user_household.id, lock=True
    )
    require_links_unchanged(
        rows,
        [move.link for move in planned.moves],
        association=f"user-household association {user_household.id}",
    )
    _move_links(session, rows, moved)


class LinkMoveService:
    """Create the copies and household reports that household links move to."""

    def __init__(
        self,
        *,
        reports: HouseholdReportCreator | None,
        households: HouseholdCopyStore | None = None,
    ) -> None:
        """Create household reports through ``reports``, copies through ``households``.

        Without ``reports``, creating them raises LinkMoveUnavailableError,
        and so does a copy without ``households``.
        """
        self._reports = reports
        self._households = households

    def create_household_reports(
        self,
        moves: Sequence[LinkMove],
        *,
        copies: Mapping[HouseholdInYear, HouseholdContent],
        requester: AccountPrincipal,
        country_id: SupportedCountryId,
    ) -> tuple[MovedLink, ...]:
        """Step (2): store the copies, then create each link's household report.

        A link whose household and year ``copies`` holds gets a household
        report of the copy, any other one of its own household. It opens no
        session: call it outside any transaction. Each copy is
        stored through the households service, an identical copy sharing one
        row, and each household report through the report service for
        ``requester``, as linking creates one. Raise
        HouseholdCopyRefusedError for a copy the households service refuses,
        and the report service's errors.
        """
        reports = require_link_move_reports(self._reports)
        copy_ids = {
            copied: store_household_copy(
                require_link_move_households(self._households),
                copy,
                country_id=country_id,
                year=copied.year,
            )
            for copied, copy in copies.items()
        }
        moved: list[MovedLink] = []
        for move in moves:
            created = create_household_report(
                reports,
                requester=requester,
                country_id=country_id,
                household_id=copy_ids.get(
                    HouseholdInYear(move.household_id, move.year), move.household_id
                ),
                report=move.report,
                variables=move.variables,
            )
            moved.append(
                MovedLink(
                    link_id=move.link.id,
                    year=move.year,
                    report_id=created.report_id,
                    run_id=created.run_id,
                )
            )
        return tuple(moved)
