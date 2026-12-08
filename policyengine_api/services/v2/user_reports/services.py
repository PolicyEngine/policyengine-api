"""Application services for native v2 user-report associations.

A saved report names a detailed-save report (``report_id``) or a v1 report
output (``legacy_report_id``), never both: v1 report numbers are not
connected to detailed-save reports, and only the production migration writes
saved reports holding both. A detailed-save report is checked with a SELECT
in the write's own transaction; one deleted before the write commits is
refused by the ``RESTRICT`` foreign key, which is answered as not found too.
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
``TeamReportPrincipal``. It names a detailed-save report, never a v1
report output, and links to no user-policy association. No user requests
its runs, so API v1 sets its ``last_run_at`` to the time it was saved, or
the time an update last changed its report or current run. Reads never
provision a
browser's unauthenticated user; one that does not exist yet owns no records.
An optional ``user_policy_id`` (the saved reform the report was run from) and
an optional ``baseline_user_policy_id`` (the saved reform it was compared with)
must each name the same owner's saved policy in the same country.

A saved report's ID is also its shareable link: anyone holding it can read
the report without a credential, minus the owner and the owner's links.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from policyengine_api.data.v2.models.base import utc_now
from policyengine_api.services.v2.associations.services import (
    require_legacy_reference,
)
from policyengine_api.services.v2.associations.validators import (
    require_one_reference,
)
from policyengine_api.services.v2.identity.services import (
    resolve_principal_user_for_read_in_session,
    resolve_principal_user_in_session,
)
from policyengine_api.services.v2.identity.types import TeamReportPrincipal
from policyengine_api.services.v2.legacy_refs.types import LegacyRecordKind
from policyengine_api.services.v2.published_reports.database_connectors.reads import (
    read_publication_row,
)
from policyengine_api.services.v2.report_run_records.database_connectors import (
    reads as record_reads,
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
    read_owned_user_policy_exists,
    read_owned_user_policy_row,
    read_owned_user_report_row,
    read_run_of_report_exists,
    read_user_report_row,
    read_user_report_rows,
)
from policyengine_api.services.v2.user_reports.database_connectors.updates import (
    update_user_report,
)
from policyengine_api.services.v2.user_reports.transformations import (
    current_run_columns,
    owned_user_report_input,
    shared_user_report_read,
    user_report_page,
    user_report_read,
    user_report_update_values,
)
from policyengine_api.services.v2.user_reports.types import UserReportListing
from policyengine_api.services.v2.user_reports.validators import (
    TEAM_REPORT_POLICY_LINK_MESSAGE,
    TEAM_REPORT_V1_REPORT_MESSAGE,
    TeamReportReferenceError,
    require_matching_budget_window,
    require_owned_user_policy,
    require_published_report_kept,
    require_report_for_current_run,
    require_run_of_report,
    require_stored_report,
    require_user_report,
)

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.data.v2.models import UserReportAssociation
    from policyengine_api.services.v2.associations.types import LegacyReferenceChecker
    from policyengine_api.services.v2.identity.types import (
        AccountPrincipal,
        UserReportOwner,
        UserReportPrincipal,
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


def resolve_writer_owner_in_session(
    session: Session, principal: UserReportPrincipal, *, country_id: str
) -> UserReportOwner:
    """Return whose associations a write reads and changes.

    A user's ID, provisioning the user on first use; a team-report principal
    is itself the owner, and the write reads and changes only the team
    reports that server created.
    """
    if isinstance(principal, TeamReportPrincipal):
        return principal
    return resolve_principal_user_in_session(
        session, principal, country_id=country_id
    ).user_id


def resolve_reader_owner_in_session(
    session: Session, principal: UserReportPrincipal, *, country_id: str
) -> UserReportOwner | None:
    """Return whose associations a read may return, provisioning no one.

    A signed-out browser that has never saved anything owns nothing: None. A
    team-report principal reads only the team reports that server created.
    """
    if isinstance(principal, TeamReportPrincipal):
        return principal
    user = resolve_principal_user_for_read_in_session(
        session, principal, country_id=country_id
    )
    return None if user is None else user.user_id


def require_writer_may_name_v1_report(
    principal: UserReportPrincipal, legacy_report_id: int | None
) -> None:
    """Raise TeamReportReferenceError when a team report names a v1 report.

    A team report names a detailed-save report only. The move of v1 report
    outputs to detailed-save reports reads each association's user, which a
    team report doesn't have. A create and an update both check before any v1
    read, so a team report's request naming a v1 report is refused the same
    way whether or not v1 holds that report.
    """
    if isinstance(principal, TeamReportPrincipal) and legacy_report_id is not None:
        raise TeamReportReferenceError(TEAM_REPORT_V1_REPORT_MESSAGE)


def validate_linked_user_policy(
    session: Session,
    *,
    owner: UserReportOwner,
    country_id: str,
    user_policy_id: UUID | None,
) -> None:
    """Check that a saved-reform link names the owner's saved policy in this country.

    A None link passes; otherwise raise AssociationLinkNotFoundError. A
    team report has no user, so it links to no user-policy association:
    TeamReportReferenceError.
    """
    if user_policy_id is None:
        return
    if isinstance(owner, TeamReportPrincipal):
        raise TeamReportReferenceError(TEAM_REPORT_POLICY_LINK_MESSAGE)
    require_owned_user_policy(
        owned=read_owned_user_policy_exists(
            session,
            user_id=owner,
            country_id=country_id,
            user_policy_id=user_policy_id,
        ),
        user_policy_id=user_policy_id,
    )


def saved_last_run_at(
    session: Session, *, owner: UserReportOwner, report_id: UUID
) -> datetime | None:
    """Return the last_run_at an association naming the report takes when saved.

    A user's is the user's newest request for one of the report's runs, or
    None. A team report has no user to have requested a run, so it takes the
    time of the save, from API v1's clock.
    """
    if isinstance(owner, TeamReportPrincipal):
        return utc_now()
    return record_reads.read_newest_report_request(
        session, user_id=owner, report_id=report_id
    )


def team_report_update_values(
    association: UserReportAssociation, values: dict[str, Any]
) -> dict[str, Any]:
    """Return a team report's update values with the last_run_at it takes.

    The time of the update, from API v1's clock, when the update changes the
    report or its current run; otherwise the stored time stays. A
    ``last_run_at`` the server sends is ignored.
    """
    kept = {name: value for name, value in values.items() if name != "last_run_at"}
    repointed = any(
        kept.get(column, getattr(association, column)) != getattr(association, column)
        for column in (
            "report_id",
            "current_report_run_id",
            "current_budget_window_run_id",
        )
    )
    return (kept | {"last_run_at": utc_now()}) if repointed else kept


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


def validate_saved_budget_window(
    report: NamedReport | None, *, budget_window_years: int | None
) -> None:
    """Check the saved window against the named report's.

    A None ``report`` passes: a v1 report output stores no window of its own.
    Otherwise raise AssociationBudgetWindowConflictError unless
    ``budget_window_years`` agrees with the report's budget window.
    """
    if report is None:
        return
    require_matching_budget_window(
        report_id=report.id,
        budget_window_size=report.budget_window_size,
        budget_window_years=budget_window_years,
    )


def validate_saved_budget_window_after_update(
    report: NamedReport | None,
    *,
    association: UserReportAssociation,
    association_input: UserReportUpdateInput,
) -> None:
    """Check the window the update leaves against the report it leaves named.

    ``report`` is that report (``report_after_update``). Only an update that
    names a report or a window is checked, so a record saved before the check
    can still be renamed.
    """
    supplied = association_input.model_fields_set
    if not supplied.intersection({"report_id", "budget_window_years"}):
        return
    validate_saved_budget_window(
        report,
        budget_window_years=(
            association_input.budget_window_years
            if "budget_window_years" in supplied
            else association.budget_window_years
        ),
    )


def validate_current_run(
    session: Session,
    *,
    report: NamedReport | None,
    current_run_id: UUID | None,
) -> dict[str, UUID | None]:
    """Check, in the write's transaction, that a current run is one of the report's.

    ``report`` is the detailed-save report the saved report names, already
    read (``read_stored_report``). Return both current-run columns, the run
    in the one for the report's type: a budget window's run is a
    budget-window run, any other report's a report run. A None
    ``current_run_id`` clears both. Raise AssociationCurrentRunConflictError
    for a run without a report or one that isn't a run of that report.
    """
    require_report_for_current_run(
        report_id=None if report is None else report.id,
        current_run_id=current_run_id,
    )
    if report is None or current_run_id is None:
        return current_run_columns(None, budget_window=False)
    budget_window = report.type == "budget_window"
    require_run_of_report(
        run_of_report=read_run_of_report_exists(
            session,
            report_id=report.id,
            run_id=current_run_id,
            budget_window=budget_window,
        ),
        run_id=current_run_id,
        report_id=report.id,
        budget_window=budget_window,
    )
    return current_run_columns(current_run_id, budget_window=budget_window)


def current_run_after_update(
    session: Session,
    *,
    association: UserReportAssociation,
    association_input: UserReportUpdateInput,
    report: NamedReport | None,
) -> dict[str, UUID | None]:
    """Return the current-run columns an update sets; empty keeps them.

    ``report`` is the report the update leaves named (``report_after_update``),
    read whenever the update supplies ``report_id`` or ``current_run_id``. A
    supplied ``current_run_id`` is checked against it
    (``validate_current_run``); naming another report without one clears the
    current run, which was a run of the report named before.
    """
    supplied = association_input.model_fields_set
    if "current_run_id" in supplied:
        return validate_current_run(
            session, report=report, current_run_id=association_input.current_run_id
        )
    if "report_id" in supplied and association_input.report_id != association.report_id:
        return current_run_columns(None, budget_window=False)
    return {}


def require_one_report_after_update(
    association: UserReportAssociation, association_input: UserReportUpdateInput
) -> None:
    """Raise AssociationReferenceConflictError if the update leaves both references.

    Only an update that names a reference is checked, so a record the
    production migration saved with both can still be renamed.
    """
    supplied = association_input.model_fields_set
    if not supplied.intersection({"report_id", "legacy_report_id"}):
        return
    require_one_reference(
        "report",
        detailed_save_id=(
            association_input.report_id
            if "report_id" in supplied
            else association.report_id
        ),
        legacy_id=(
            association_input.legacy_report_id
            if "legacy_report_id" in supplied
            else association.legacy_report_id
        ),
    )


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
    ) -> None:
        """Open sessions through ``database_session``.

        ``legacy_references`` checks v1 report outputs before a write. Without
        it, creating a saved report or repointing one raises
        LegacyReferenceCheckUnavailableError.
        """
        self._database_session = database_session
        self._legacy_references = legacy_references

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
        names a detailed-save report: a ``legacy_report_id`` raises
        TeamReportReferenceError before any v1 read, and so does a
        saved-reform link. Its ``last_run_at`` is the time of the save.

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
        """
        country_id = association_input.country_id
        require_one_reference(
            "report",
            detailed_save_id=association_input.report_id,
            legacy_id=association_input.legacy_report_id,
        )
        require_writer_may_name_v1_report(principal, association_input.legacy_report_id)
        if association_input.legacy_report_id is not None:
            self._require_legacy_report(
                country_id=country_id,
                legacy_report_id=association_input.legacy_report_id,
            )
        with self._database_session.transaction() as session:
            owner = resolve_writer_owner_in_session(
                session, principal, country_id=country_id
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
                association_input, owner=owner
            ).model_copy(
                update=validate_current_run(
                    session,
                    report=report,
                    current_run_id=association_input.current_run_id,
                )
            )
            if association_input.report_id is not None:
                creation_input = creation_input.model_copy(
                    update={
                        "last_run_at": saved_last_run_at(
                            session,
                            owner=owner,
                            report_id=association_input.report_id,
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
        """Read a saved report for anyone holding its link; no credential."""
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
            )

    def list_user_reports(
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        legacy_report_id: int | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> UserReportPage:
        """Return a page of the principal's saved reports in this country.

        With ``legacy_report_id``, only saves of that v1 report output are listed.
        A signed-out browser that has never saved anything gets an empty page and
        is not provisioned.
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
                    offset=offset,
                    limit=limit,
                ),
            )
            return user_report_page(rows, offset=offset, limit=limit)

    def patch_user_report(
        self,
        *,
        principal: UserReportPrincipal,
        country_id: str,
        association_id: UUID,
        association_input: UserReportUpdateInput,
    ) -> UserReportRead:
        """Update the supplied fields of one of the principal's saved reports.

        A new ``legacy_report_id`` is checked in v1 first and a new
        ``report_id`` in the write's transaction, as on create, and a supplied
        saved-reform link must name the owner's saved policy in this country.
        Raise AssociationReferenceConflictError when the update would leave
        the saved report naming both, AssociationBudgetWindowConflictError
        when it would leave a ``budget_window_years`` that disagrees with the
        named report's budget window, PublishedUserReportRepointError when it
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
        reports, which have no user; one names a detailed-save report from its
        creation, which can't be cleared, and a ``legacy_report_id`` or a
        saved-reform link raises TeamReportReferenceError, the former before
        any v1 read. A team report's ``last_run_at`` becomes the time of an
        update that changes its report or current run, whatever is sent.
        """
        require_one_reference(
            "report",
            detailed_save_id=association_input.report_id,
            legacy_id=association_input.legacy_report_id,
        )
        require_writer_may_name_v1_report(principal, association_input.legacy_report_id)
        if association_input.legacy_report_id is not None:
            self._require_legacy_report(
                country_id=country_id,
                legacy_report_id=association_input.legacy_report_id,
            )
        with self._database_session.transaction() as session:
            owner = resolve_writer_owner_in_session(
                session, principal, country_id=country_id
            )
            # Locked, so a publish of this saved report, which locks it too,
            # can't read its name or report while this changes them.
            association = require_user_report(
                lock_owned_user_report_row(
                    session,
                    owner=owner,
                    country_id=country_id,
                    association_id=association_id,
                ),
                association_id=association_id,
            )
            require_one_report_after_update(association, association_input)
            if {"report_id", "name"} & association_input.model_fields_set:
                require_published_report_kept(
                    association=association,
                    association_input=association_input,
                    published=read_publication_row(
                        session, user_report_id=association.id
                    )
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
                        country_id=country_id,
                        user_policy_id=getattr(association_input, link_field),
                    )
            values = user_report_update_values(association_input)
            report_id = values.get("report_id", association.report_id)
            values |= current_run_after_update(
                session,
                association=association,
                association_input=association_input,
                report=report,
            )
            if isinstance(owner, TeamReportPrincipal):
                values = team_report_update_values(association, values)
            elif (
                report_id is not None
                and {
                    "report_id",
                    "last_run_at",
                }
                & association_input.model_fields_set
            ):
                values["last_run_at"] = saved_last_run_at(
                    session, owner=owner, report_id=report_id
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
