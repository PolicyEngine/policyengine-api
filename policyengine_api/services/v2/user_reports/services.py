"""Application services for native v2 user-report associations.

A saved report names a detailed-save report (``report_id``) or a v1 report
output (``legacy_report_id``), never both: v1 report numbers are not
connected to detailed-save reports, and only the production migration writes
saved reports holding both. An update naming a detailed-save report clears
the API v1 report number of a saved report that has one, unless it names the
report the saved report already names beside it; naming an API v1 report output
for a saved report that names a detailed-save report, or naming both, is
refused. A detailed-save report is
checked with a SELECT in the write's own transaction; one deleted before the
write commits is refused by the ``RESTRICT`` foreign key, which is answered
as not found too.
A saved report naming one gives that report's own budget window as
``budget_window_years``, or none for a report without a window of two or
more years. Its ``last_run_at`` is the owner's newest request for one of
that report's runs (``user_report_run_associations``), or null without one,
set when it is saved or repointed and as the owner asks for runs, whatever
a caller sends; a saved report naming only a v1 report output keeps the
caller's ``last_run_at``. Its current run, the run of its detailed-save
report its page shows, is one of that report's runs (a budget window's
budget-window run, else a report run), checked in the write's transaction and
held to it by foreign keys; only the owner sets it, saving the report or with
an update, and an update naming another report clears it unless it gives one
of that report's runs.
The owner always comes from the verified session principal (a signed-in user
or a signed-out browser), and v1 references are checked in a short read-only
v1 transaction before the v2 transaction opens. A team report is the one
exception: a user-report association with no user, which a server holding
the team-report permission writes through the same functions with a
``TeamReportPrincipal``. It names a detailed-save report or a v1 report
output, as a user's association does, and links to no user-policy
association. No user requests its runs, so API v1 sets its
``last_run_at`` to the time it was saved, or the time an update last
changed its report, detailed-save or v1, or its current run. Reads never
provision a browser's unauthenticated user; one that does not exist yet
owns no records.
An optional ``user_policy_id`` (the saved reform the report was run from) and
an optional ``baseline_user_policy_id`` (the saved reform it was compared with)
must each name the same owner's saved policy in the same country.

A saved report's ID is also its shareable link: anyone holding it can read
the report without a credential, minus the owner and the owner's links. The
household links are listed there only while the owner shows them
(``show_households``, false until the owner sets it).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from policyengine_api.services.v2.associations.services import (
    require_legacy_reference,
)
from policyengine_api.services.v2.associations.validators import (
    require_one_reference,
)
from policyengine_api.services.v2.identity.services import (
    resolve_principal_user_for_read_in_session,
)
from policyengine_api.services.v2.identity.types import TeamReportPrincipal
from policyengine_api.services.v2.legacy_refs.types import LegacyRecordKind
from policyengine_api.services.v2.published_reports.database_connectors.reads import (
    read_publication_row,
)
from policyengine_api.services.v2.user_report_households.database_connectors import (
    reads as link_reads,
)
from policyengine_api.services.v2.user_report_households.moves.services import (
    LinkMoveService,
    lock_report_moves_user_households,
    move_report_links,
    read_report_moves,
)
from policyengine_api.services.v2.user_report_households.validators import (
    link_household_id,
)
from policyengine_api.services.v2.user_reports.database_connectors.creates import (
    create_user_report,
)
from policyengine_api.services.v2.user_reports.database_connectors.deletes import (
    delete_user_report,
)
from policyengine_api.services.v2.user_reports.database_connectors.reads import (
    lock_owned_user_report_row,
    read_all_user_report_rows,
    read_named_report,
    read_owned_user_policy_row,
    read_owned_user_report_row,
    read_user_report_row,
    read_user_report_rows,
)
from policyengine_api.services.v2.user_reports.database_connectors.updates import (
    update_user_report,
)
from policyengine_api.services.v2.user_reports.owners.services import (
    copy_source_owner_chooses_run,
    refuse_team_report_archive,
    resolve_creator_in_session,
    resolve_reader_owner_in_session,
    resolve_writer_owner_in_session,
    saved_last_run_at,
    team_report_update_values,
    validate_linked_user_policy,
)
from policyengine_api.services.v2.user_reports.report_checks.services import (
    current_run_after_update,
    moved_references_after_update,
    require_one_report_after_update,
    validate_current_run,
    validate_saved_budget_window,
    validate_saved_budget_window_after_update,
)
from policyengine_api.services.v2.user_reports.transformations import (
    owned_user_report_input,
    shared_report_household_read,
    shared_user_report_read,
    user_report_page,
    user_report_read,
    user_report_update_values,
)
from policyengine_api.services.v2.user_reports.types import UserReportListing
from policyengine_api.services.v2.user_reports.validators import (
    require_published_report_kept,
    require_stored_report,
    require_user_report,
)

if TYPE_CHECKING:
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.data.v2.models import UserReportAssociation
    from policyengine_api.services.v2.associations.types import LegacyReferenceChecker
    from policyengine_api.services.v2.identity.types import (
        AccountPrincipal,
        UserReportOwner,
        UserReportPrincipal,
    )
    from policyengine_api.services.v2.user_report_households.types import (
        HouseholdCopyStore,
        HouseholdReportCreator,
    )
    from policyengine_api.services.v2.user_reports.database_session import (
        UserReportDatabaseSession,
    )
    from policyengine_api.services.v2.user_reports.types import (
        NamedReport,
        SharedUserReportRead,
        UserReportCreateFields,
        UserReportPage,
        UserReportRead,
        UserReportUpdateInput,
    )
    from policyengine_api.supported_countries import SupportedCountryId

# Moved to ``owners.services`` and ``report_checks.services`` when this module
# reached its length limit, and still importable from here.
__all__ = [
    "current_run_after_update",
    "require_one_report_after_update",
    "resolve_reader_owner_in_session",
    "resolve_writer_owner_in_session",
    "saved_last_run_at",
    "team_report_update_values",
    "validate_current_run",
    "validate_linked_user_policy",
    "validate_saved_budget_window",
    "validate_saved_budget_window_after_update",
]


def read_stored_report(
    session: Session, *, country_id: str, report_id: UUID | None
) -> NamedReport | None:
    """Read, in the write's transaction, the detailed-save report a saved report names.

    This is the write's one read of the report: its budget window and current
    run are checked against what it returns. A None ``report_id`` returns
    None; otherwise raise AssociationReportNotFoundError unless the country
    stores the report.
    """
    if report_id is None:
        return None
    return require_stored_report(
        read_named_report(session, country_id=country_id, report_id=report_id),
        report_id=report_id,
        country_id=country_id,
    )


def report_after_update(
    session: Session,
    *,
    association: UserReportAssociation,
    association_input: UserReportUpdateInput,
) -> NamedReport | None:
    """Read the detailed-save report the update leaves named, if the update checks it.

    A supplied ``report_id`` is read, and must be stored in the country
    (``read_stored_report``). The saved report's own report is read only
    when the update supplies a field checked against it,
    ``budget_window_years`` or ``current_run_id``. None means the update
    leaves no report named, or checks nothing against it.
    """
    supplied = association_input.model_fields_set
    if "report_id" in supplied:
        report_id = association_input.report_id
    elif supplied.intersection({"budget_window_years", "current_run_id"}):
        report_id = association.report_id
    else:
        return None
    return read_stored_report(
        session, country_id=association.country_id, report_id=report_id
    )


def lock_user_report(
    session: Session,
    *,
    owner: UserReportOwner,
    country_id: str,
    association_id: UUID,
) -> UserReportAssociation:
    """Return the owner's user-report association, locked (FOR UPDATE).

    The lock holds until the transaction ends, so a publish of the
    association, which locks it too, can't read its name or report while an
    update changes them. Raise UserReportNotFoundError when the owner has
    none with this ID in the country. For a team-report principal, the owner
    is the server that created the team report.
    """
    return require_user_report(
        lock_owned_user_report_row(
            session,
            owner=owner,
            country_id=country_id,
            association_id=association_id,
        ),
        association_id=association_id,
    )


def checked_update_values(
    session: Session,
    *,
    owner: UserReportOwner,
    association: UserReportAssociation,
    association_input: UserReportUpdateInput,
) -> dict[str, Any]:
    """Check an update of a user-report association; return the values it sets.

    ``association`` is locked (``lock_user_report``). Raise what
    ``V2UserReportService.patch_user_report`` documents.
    """
    require_one_report_after_update(association, association_input)
    if {"report_id", "name"} & association_input.model_fields_set:
        require_published_report_kept(
            association=association,
            association_input=association_input,
            published=read_publication_row(session, user_report_id=association.id)
            is not None,
        )
    report = report_after_update(
        session, association=association, association_input=association_input
    )
    validate_saved_budget_window_after_update(
        report, association=association, association_input=association_input
    )
    for link_field in ("user_policy_id", "baseline_user_policy_id"):
        if link_field in association_input.model_fields_set:
            validate_linked_user_policy(
                session,
                owner=owner,
                country_id=association.country_id,
                user_policy_id=getattr(association_input, link_field),
            )
    values = user_report_update_values(association_input)
    values |= moved_references_after_update(association, association_input)
    report_id = values.get("report_id", association.report_id)
    values |= current_run_after_update(
        session,
        association=association,
        association_input=association_input,
        report=report,
    )
    if isinstance(owner, TeamReportPrincipal):
        return team_report_update_values(association, values)
    # An update never sets a reference to null, so one supplying report_id
    # leaves a detailed-save report named; one supplying only last_run_at to
    # an association naming only a v1 report output keeps the time sent.
    if {"report_id", "last_run_at"} & association_input.model_fields_set:
        values["last_run_at"] = saved_last_run_at(
            session,
            owner=owner,
            report_id=report_id,
            sent=values.get("last_run_at"),
        )
    return values


def read_all_user_reports(
    session: Session, *, user_id: UUID
) -> tuple[UserReportRead, ...]:
    """Return every report association owned by a user, across countries."""
    return tuple(
        user_report_read(row)
        for row in read_all_user_report_rows(session, user_id=user_id)
    )


class V2UserReportService:
    """Sequence owner-scoped association operations through explicit sessions."""

    def __init__(
        self,
        database_session: UserReportDatabaseSession,
        legacy_references: LegacyReferenceChecker | None = None,
        *,
        reports: HouseholdReportCreator | None = None,
        households: HouseholdCopyStore | None = None,
    ) -> None:
        """Open sessions through ``database_session``.

        ``legacy_references`` checks v1 report outputs before a write. Without
        it, creating a saved report or repointing one raises
        LegacyReferenceCheckUnavailableError. ``reports`` creates the
        household reports that household links move to when an update names
        another report, and ``households`` stores the copies of the
        households whose links move to another year; without the one it
        needs, that update raises LinkMoveUnavailableError.
        """
        self._database_session = database_session
        self._legacy_references = legacy_references
        self._link_moves = LinkMoveService(reports=reports, households=households)

    def _require_legacy_report(self, *, country_id: str, legacy_report_id: int) -> None:
        require_legacy_reference(
            self._legacy_references,
            LegacyRecordKind.REPORT,
            country_id=country_id,
            legacy_id=legacy_report_id,
        )

    def create_user_report(
        self,
        *,
        principal: UserReportPrincipal,
        association_input: UserReportCreateFields,
    ) -> UserReportRead:
        """Save a report for the principal, provisioning its v2 user if needed.

        A team-report principal saves a team report, with no user, which
        names a detailed-save report or a v1 report output as a user's
        association does; a saved-reform link raises
        TeamReportReferenceError. Its ``last_run_at`` is the time of the
        save, whichever report it names.

        A request naming both a report_id and a legacy_report_id raises
        AssociationReferenceConflictError. A v1 report is checked first, in a
        read-only v1 transaction, and LegacyReferenceNotFoundError is raised
        if it does not exist in the country; a detailed-save report is
        checked in the write's transaction, and
        AssociationReportNotFoundError is raised if the country has none, or
        AssociationBudgetWindowConflictError if ``budget_window_years``
        disagrees with its budget window. Each saved-reform link must name the
        owner's saved policy in the same country, or
        AssociationLinkNotFoundError is raised. A saved detailed-save report's
        ``last_run_at`` is the owner's newest request for one of its runs, or
        null, whatever the caller sends. A ``current_run_id`` must be one of
        the detailed-save report's runs, or AssociationCurrentRunConflictError
        is raised; without one the saved report has no current run.

        ``owner_chooses_run`` is true for a team report, for an author's or
        admin's association, and for a copy whose
        ``copied_from_user_report_id`` names an association where it is true.
        That source must be in the country (else CopySourceNotFoundError) and
        name the same report (else CopySourceReportConflictError).
        """
        country_id = association_input.country_id
        require_one_reference(
            "report",
            detailed_save_id=association_input.report_id,
            legacy_id=association_input.legacy_report_id,
        )
        if association_input.legacy_report_id is not None:
            self._require_legacy_report(
                country_id=country_id,
                legacy_report_id=association_input.legacy_report_id,
            )
        with self._database_session.transaction() as session:
            creator = resolve_creator_in_session(
                session, principal, country_id=country_id
            )
            owner = creator.owner
            source_chooses_run = copy_source_owner_chooses_run(
                session, association_input
            )
            report = read_stored_report(
                session, country_id=country_id, report_id=association_input.report_id
            )
            validate_saved_budget_window(
                report, budget_window_years=association_input.budget_window_years
            )
            for linked_user_policy_id in (
                association_input.user_policy_id,
                association_input.baseline_user_policy_id,
            ):
                validate_linked_user_policy(
                    session,
                    owner=owner,
                    country_id=association_input.country_id,
                    user_policy_id=linked_user_policy_id,
                )
            creation_input = owned_user_report_input(
                association_input,
                owner=owner,
                owner_chooses_run=creator.owner_chooses_run or source_chooses_run,
            ).model_copy(
                update=validate_current_run(
                    session,
                    report=report,
                    current_run_id=association_input.current_run_id,
                )
            )
            creation_input = creation_input.model_copy(
                update={
                    "last_run_at": saved_last_run_at(
                        session,
                        owner=owner,
                        report_id=association_input.report_id,
                        sent=creation_input.last_run_at,
                    )
                }
            )
            return user_report_read(create_user_report(session, creation_input))

    def get_user_report(
        self,
        *,
        principal: UserReportPrincipal,
        country_id: str,
        association_id: UUID,
    ) -> UserReportRead:
        """Return the principal's saved report, or raise UserReportNotFoundError.

        The report must be in this country. A signed-out browser that has never
        saved anything owns nothing, and is not provisioned by the read. A
        team-report principal reads only the team reports it created.
        """
        with self._database_session.transaction() as session:
            owner = resolve_reader_owner_in_session(
                session, principal, country_id=country_id
            )
            return user_report_read(
                require_user_report(
                    None
                    if owner is None
                    else read_owned_user_report_row(
                        session,
                        owner=owner,
                        country_id=country_id,
                        association_id=association_id,
                    ),
                    association_id=association_id,
                )
            )

    def get_shared_user_report(
        self,
        *,
        country_id: str,
        association_id: UUID,
    ) -> SharedUserReportRead:
        """Read a saved report for anyone holding its link; no credential.

        While the owner shows them (``show_households``), it lists the
        user-report association's household links in the order they were
        added, each with its user-household association's name, whether or not
        the report is published. Otherwise it lists none, as for a saved
        report that has none.
        """
        with self._database_session.transaction() as session:
            association = require_user_report(
                read_user_report_row(
                    session,
                    country_id=country_id,
                    association_id=association_id,
                ),
                association_id=association_id,
            )
            baseline_user_policy_id = association.baseline_user_policy_id
            links = link_reads.read_shared_link_rows_with_names(
                session, user_report_id=association.id
            )
            return shared_user_report_read(
                association,
                baseline_reform=(
                    None
                    if baseline_user_policy_id is None or association.user_id is None
                    else read_owned_user_policy_row(
                        session,
                        user_id=association.user_id,
                        country_id=country_id,
                        user_policy_id=baseline_user_policy_id,
                    )
                ),
                households=tuple(
                    shared_report_household_read(
                        link,
                        name=name,
                        household_id=link_household_id(
                            household_id, report_id=link.report_id
                        ),
                    )
                    for link, name, household_id in links
                ),
            )

    def list_user_reports(  # noqa: PLR0913  # the caller and country, then each filter and the page
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        legacy_report_id: int | None = None,
        user_household_id: UUID | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> UserReportPage:
        """Return a page of the principal's saved reports in this country.

        With ``legacy_report_id``, only saves of that v1 report output are listed.
        With ``user_household_id``, only those that include that user-household
        association of the principal's: those naming a household report of its
        household, and the society-wide ones it is linked to; another
        person's association, or an unknown ID, lists none. A signed-out
        browser that has never saved anything gets an empty page and is not
        provisioned.
        """
        with self._database_session.transaction() as session:
            owner = resolve_principal_user_for_read_in_session(
                session, principal, country_id=country_id
            )
            if owner is None:
                return user_report_page([], offset=offset, limit=limit)
            rows = read_user_report_rows(
                session,
                UserReportListing(
                    country_id=country_id,
                    user_id=owner.user_id,
                    legacy_report_id=legacy_report_id,
                    user_household_id=user_household_id,
                    offset=offset,
                    limit=limit,
                ),
            )
            return user_report_page(rows, offset=offset, limit=limit)

    def patch_user_report(
        self,
        *,
        principal: UserReportPrincipal,
        country_id: SupportedCountryId,
        association_id: UUID,
        association_input: UserReportUpdateInput,
    ) -> UserReportRead:
        """Update the supplied fields of one of the principal's saved reports.

        A new ``legacy_report_id`` is checked in v1 first and a new
        ``report_id`` in the write's transaction, as on create, and a supplied
        saved-reform link must name the owner's saved policy in this country.
        Raise AssociationReferenceConflictError when the update would leave
        the saved report naming both, except that an update naming a
        detailed-save report and no API v1 report output clears the saved
        report's ``legacy_report_id`` (and one naming the report that the
        move of API v1 report outputs gave it keeps both);
        AssociationBudgetWindowConflictError when it would
        leave a ``budget_window_years`` that disagrees with the named
        report's budget window, PublishedUserReportRepointError when it
        would name another report for a published saved report,
        PublishedUserReportNameRequiredError when it would clear a published
        saved report's name, the page's title, and UserReportNotFoundError if
        the principal has no such report in this country. A saved report that
        names a detailed-save report after the update, and whose ``report_id``
        or ``last_run_at`` the update supplies, takes the owner's newest
        request for one of that report's runs as ``last_run_at``, or null. A
        supplied ``current_run_id`` must be one of the runs of the report the
        update leaves named, or AssociationCurrentRunConflictError is raised,
        and null clears it; an update naming another report without one
        clears the current run. A team-report principal updates only team
        reports, which have no user, and names a detailed-save report or a
        v1 report output as a user does. ``archived`` raises
        TeamReportReferenceError before anything else is checked, and so does
        a saved-reform link, once it is checked. A team report's
        ``last_run_at`` becomes the time of an update that changes its
        report, detailed-save or v1, or its current run, whatever is sent.

        A user's update naming another report moves the user-report
        association's household links with it, each to a household report of
        the household it calculates under the new report, created through the
        simulation service between two transactions (``moves.services``). A
        link for a year the new report doesn't calculate moves to that
        report's first year, to a household report of the household's copy
        into it, and is deleted instead when the same user-household
        association has another link ending in that year. Raise
        UserReportHouseholdConflictError, changing nothing, when the new
        report isn't an economy report or a budget window, or the association
        or its links changed while the household reports were created;
        HouseholdCopyRefusedError, changing nothing, when a household can't
        be copied; and the report service's errors. A team report has no
        household links, so its update moves none.
        """
        refuse_team_report_archive(
            principal=principal, association_input=association_input
        )
        require_one_reference(
            "report",
            detailed_save_id=association_input.report_id,
            legacy_id=association_input.legacy_report_id,
        )
        if association_input.legacy_report_id is not None:
            self._require_legacy_report(
                country_id=country_id,
                legacy_report_id=association_input.legacy_report_id,
            )
        with self._database_session.transaction() as session:
            owner = resolve_writer_owner_in_session(
                session, principal, country_id=country_id
            )
            association = lock_user_report(
                session,
                owner=owner,
                country_id=country_id,
                association_id=association_id,
            )
            values = checked_update_values(
                session,
                owner=owner,
                association=association,
                association_input=association_input,
            )
            if isinstance(principal, TeamReportPrincipal):
                # A link row's user_id is required, and its key needs a
                # user-report association with that user, so no link names a
                # team report and there is none to move.
                return user_report_read(
                    update_user_report(session, association, values)
                )
            report_id = values.get("report_id", association.report_id)
            planned = (
                None
                if report_id == association.report_id
                else read_report_moves(
                    session, user_report=association, report_id=report_id
                )
            )
            if planned is None:
                return user_report_read(
                    update_user_report(session, association, values)
                )
        moved = self._link_moves.create_household_reports(
            planned.moves,
            copies=planned.copies,
            requester=principal,
            country_id=country_id,
        )
        with self._database_session.transaction() as session:
            owner = resolve_writer_owner_in_session(
                session, principal, country_id=country_id
            )
            lock_report_moves_user_households(session, planned, country_id=country_id)
            association = lock_user_report(
                session,
                owner=owner,
                country_id=country_id,
                association_id=association_id,
            )
            # Refuses with 409 when the association or its links changed
            # meanwhile, before the update is checked again against it.
            move_report_links(session, planned, moved, user_report=association)
            values = checked_update_values(
                session,
                owner=owner,
                association=association,
                association_input=association_input,
            )
            return user_report_read(update_user_report(session, association, values))

    def delete_user_report(
        self,
        *,
        principal: UserReportPrincipal,
        country_id: str,
        association_id: UUID,
    ) -> None:
        """Delete one of the principal's saved reports in this country.

        Raise UserReportNotFoundError if the principal has no such report. A
        team-report principal deletes only team reports, which have no user.
        """
        with self._database_session.transaction() as session:
            owner = resolve_writer_owner_in_session(
                session, principal, country_id=country_id
            )
            delete_user_report(
                session,
                require_user_report(
                    read_owned_user_report_row(
                        session,
                        owner=owner,
                        country_id=country_id,
                        association_id=association_id,
                    ),
                    association_id=association_id,
                ),
            )
