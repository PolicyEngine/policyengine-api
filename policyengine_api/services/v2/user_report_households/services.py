"""Link user-household associations to a society-wide user-report association.

A link is one of the owner's user-household associations, one year of their
user-report association naming an economy report or a budget window, and the
household report calculated for it: the household, or its copy into that
year, under the society-wide report's baseline and reform policies and
dynamics. Linking runs in three steps, so no transaction stays open while
the simulation service works: (1) one transaction reads and checks both
associations, the report and the household, and makes the household's copy
into the year when it needs one; (2) outside any transaction, that copy is
stored through the households service and the household report is created
through the report service; (3) one transaction resolves the principal
again, locks both associations, checks that they still name what step (1)
read, and inserts the link.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.services.v2.identity.services import (
    resolve_principal_user_for_read_in_session,
    resolve_principal_user_in_session,
)
from policyengine_api.services.v2.user_households.database_connectors.reads import (
    read_owned_user_household_row,
)
from policyengine_api.services.v2.user_report_households.database_connectors import (
    creates as link_creates,
)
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
from policyengine_api.services.v2.user_report_households.transformations import (
    copy_household_into_year,
    needs_copy_into_year,
    user_report_household_read,
)
from policyengine_api.services.v2.user_report_households.types import (
    HouseholdContent,
    LinkedAssociations,
    LinkRequest,
    UserReportHouseholdCreation,
    UserReportHouseholdToStore,
)
from policyengine_api.services.v2.user_report_households.validators import (
    link_household_id,
    link_year,
    require_associations_unchanged,
    require_copy_agreed,
    require_household,
    require_link,
    require_link_owner,
    require_run_of_link_report,
    require_same_link_owner,
    require_society_wide_report,
    require_stored_link,
    require_user_household_to_link,
    require_v2_household,
)
from policyengine_api.services.v2.user_reports.database_connectors.reads import (
    lock_owned_user_report_row,
    read_owned_user_report_row,
    read_run_of_report_exists,
)
from policyengine_api.services.v2.user_reports.validators import require_user_report

if TYPE_CHECKING:
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.data.v2.models import (
        UserHouseholdAssociation,
        UserReportAssociation,
        UserReportUserHousehold,
    )
    from policyengine_api.services.v2.identity.types import AccountPrincipal
    from policyengine_api.services.v2.user_report_households.database_session import (
        UserReportHouseholdDatabaseSession,
    )
    from policyengine_api.services.v2.user_report_households.types import (
        CreatedHouseholdReport,
        HouseholdCopyStore,
        HouseholdReportCreator,
        UserReportHouseholdCreateFields,
        UserReportHouseholdRead,
        UserReportHouseholdUpdateInput,
    )
    from policyengine_api.supported_countries import SupportedCountryId


def _owned_user_report(
    session: Session,
    principal: AccountPrincipal,
    *,
    country_id: str,
    user_report_id: UUID,
) -> UserReportAssociation:
    """Return the principal's user-report association, or raise UserReportNotFoundError.

    A signed-out browser that has never saved anything owns none, and is not
    provisioned by the request.
    """
    owner = resolve_principal_user_for_read_in_session(
        session, principal, country_id=country_id
    )
    return require_user_report(
        None
        if owner is None
        else read_owned_user_report_row(
            session,
            owner=owner.user_id,
            country_id=country_id,
            association_id=user_report_id,
        ),
        association_id=user_report_id,
    )


def _lock_user_household_to_link(
    session: Session, request: LinkRequest, *, country_id: str
) -> UserHouseholdAssociation:
    """Return the link's user-household association, locked (FOR SHARE), or raise.

    When the owner has no such user-household association, the user-report
    association is read without a lock, so the lock order stays
    user-household associations, then user-report associations. When it is
    gone too, the owner's associations were deleted or moved to another user
    since step (1): raise UserReportNotFoundError, as step (1) and both
    PATCHes do for that state. Otherwise only the user-household
    association was deleted: raise AssociationLinkNotFoundError.
    """
    associations = request.associations
    user_household = link_reads.lock_owned_user_household_row(
        session,
        user_id=request.user_id,
        country_id=country_id,
        association_id=associations.user_household_id,
    )
    if user_household is None:
        require_user_report(
            read_owned_user_report_row(
                session,
                owner=request.user_id,
                country_id=country_id,
                association_id=associations.user_report_id,
            ),
            association_id=associations.user_report_id,
        )
    return require_user_household_to_link(
        user_household, user_household_id=associations.user_household_id
    )


def _link_read(
    session: Session, link: UserReportUserHousehold
) -> UserReportHouseholdRead:
    return user_report_household_read(
        link,
        household_id=link_household_id(
            link_reads.read_report_household_id(session, report_id=link.report_id),
            report_id=link.report_id,
        ),
    )


def read_all_user_report_households(
    session: Session, *, user_id: UUID
) -> tuple[UserReportHouseholdRead, ...]:
    """Return every household link a user owns, across countries, for the export.

    They come in the order they were added, with the link routes' fields.
    """
    return tuple(
        user_report_household_read(
            link,
            household_id=link_household_id(household_id, report_id=link.report_id),
        )
        for link, household_id in link_reads.read_all_link_rows(
            session, user_id=user_id
        )
    )


class V2UserReportHouseholdService:
    """Read, add, change and delete the links of a user-report association."""

    def __init__(
        self,
        database_session: UserReportHouseholdDatabaseSession,
        *,
        reports: HouseholdReportCreator,
        households: HouseholdCopyStore,
    ) -> None:
        """Open transactions through ``database_session``.

        ``reports`` creates household reports through the simulation
        service, and ``households`` stores a household's copy into a year.
        """
        self._database_session = database_session
        self._reports = reports
        self._households = households

    def list_user_report_households(
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        user_report_id: UUID,
    ) -> tuple[UserReportHouseholdRead, ...]:
        """Return the association's links in the order they were added.

        Raise UserReportNotFoundError when the principal has no such
        user-report association in the country.
        """
        with self._database_session.transaction() as session:
            user_report = _owned_user_report(
                session,
                principal,
                country_id=country_id,
                user_report_id=user_report_id,
            )
            return tuple(
                user_report_household_read(
                    link,
                    household_id=link_household_id(
                        household_id, report_id=link.report_id
                    ),
                )
                for link, household_id in link_reads.read_link_rows(
                    session, user_report_id=user_report.id
                )
            )

    def create_user_report_household(
        self,
        *,
        principal: AccountPrincipal,
        country_id: SupportedCountryId,
        user_report_id: UUID,
        link_input: UserReportHouseholdCreateFields,
    ) -> UserReportHouseholdCreation:
        """Link the principal's user-household association to their user-report one.

        The link already stored for the two associations and the year is
        returned as it is (``created`` False). Otherwise the household, or
        its copy into the year when the request agrees to one, is calculated
        in a new household report under the society-wide report's policies
        and dynamics, and the link names it and its run. A household that
        can't be copied into the year is refused before the request is asked
        to agree to a copy, so only a copy that can be made is asked for.

        Raise UserReportNotFoundError (no such user-report association, or
        the owner's associations deleted or moved to another user while the
        report was created: a deleted account, or a browser merged into an
        account that already had a user), AssociationLinkNotFoundError (no
        such user-household association, or one deleted while the report
        was created),
        UserReportHouseholdConflictError (a report that isn't society-wide,
        an API v1 household, a year the report doesn't have, a household of
        another year that can be copied, without ``copy_into_year``, or an
        association changed while the report was created),
        HouseholdCopyRefusedError (a household that can't be copied into
        the year, or a copy the households service refuses),
        StandardUserRequiresSignInError (a browser's credential naming a
        user who signed in while the report was created), and the report
        service's errors.
        """
        request = self._read_link_request(
            principal=principal,
            country_id=country_id,
            user_report_id=user_report_id,
            link_input=link_input,
        )
        if isinstance(request, UserReportHouseholdCreation):
            return request
        created = create_household_report(
            self._reports,
            requester=principal,
            country_id=country_id,
            household_id=self._household_in_year(request, country_id=country_id),
            report=request.report,
            variables=link_input.variables,
        )
        return self._store_link(
            request, created, principal=principal, country_id=country_id
        )

    def patch_user_report_household(
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        user_report_id: UUID,
        link_id: UUID,
        link_input: UserReportHouseholdUpdateInput,
    ) -> UserReportHouseholdRead:
        """Set the run of the link's household report that the link shows.

        Raise UserReportNotFoundError or UserReportHouseholdNotFoundError
        when the principal's user-report association, or its link, isn't
        found, and UserReportHouseholdConflictError when the run isn't one of
        the link's household report's runs.
        """
        with self._database_session.transaction() as session:
            user_report = _owned_user_report(
                session,
                principal,
                country_id=country_id,
                user_report_id=user_report_id,
            )
            link = require_link(
                link_reads.read_link_of_user_report(
                    session,
                    user_report_id=user_report.id,
                    link_id=link_id,
                    lock=True,
                ),
                user_report_id=user_report.id,
                link_id=link_id,
            )
            require_run_of_link_report(
                run_exists=read_run_of_report_exists(
                    session,
                    report_id=link.report_id,
                    run_id=link_input.current_run_id,
                    budget_window=False,
                ),
                run_id=link_input.current_run_id,
                report_id=link.report_id,
            )
            return _link_read(
                session,
                link_updates.update_link_current_run(
                    session, link, current_run_id=link_input.current_run_id
                ),
            )

    def delete_user_report_household(
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        user_report_id: UUID,
        link_id: UUID,
    ) -> None:
        """Delete the link; the associations, household, report and runs stay.

        Raise UserReportNotFoundError or UserReportHouseholdNotFoundError
        when the principal's user-report association, or its link, isn't
        found.
        """
        with self._database_session.transaction() as session:
            user_report = _owned_user_report(
                session,
                principal,
                country_id=country_id,
                user_report_id=user_report_id,
            )
            link_deletes.delete_link_row(
                session,
                require_link(
                    link_reads.read_link_of_user_report(
                        session,
                        user_report_id=user_report.id,
                        link_id=link_id,
                    ),
                    user_report_id=user_report.id,
                    link_id=link_id,
                ),
            )

    def _read_link_request(
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        user_report_id: UUID,
        link_input: UserReportHouseholdCreateFields,
    ) -> LinkRequest | UserReportHouseholdCreation:
        """Step (1): read and check what the link names, in one transaction.

        Return the link already stored for the associations and year, or
        what the next steps need to create one.
        """
        with self._database_session.transaction() as session:
            user_report = _owned_user_report(
                session,
                principal,
                country_id=country_id,
                user_report_id=user_report_id,
            )
            report = require_society_wide_report(
                None
                if user_report.report_id is None
                else link_reads.read_linked_report(
                    session, report_id=user_report.report_id
                ),
                user_report_id=user_report.id,
            )
            owner_id = require_link_owner(user_report)
            user_household = require_user_household_to_link(
                read_owned_user_household_row(
                    session,
                    user_id=owner_id,
                    country_id=country_id,
                    association_id=link_input.user_household_id,
                ),
                user_household_id=link_input.user_household_id,
            )
            household_id = require_v2_household(user_household)
            year = link_year(report, requested_year=link_input.year)
            stored = link_reads.read_link_row(
                session,
                user_report_id=user_report.id,
                user_household_id=user_household.id,
                year=year,
            )
            if stored is not None:
                return UserReportHouseholdCreation(
                    item=_link_read(session, stored), created=False
                )
            household = require_household(
                link_reads.read_household(session, household_id=household_id),
                household_id=household_id,
            )
            content = HouseholdContent(
                default_year=household.default_year,
                household_data=household.household_data,
            )
            # Raises HouseholdCopyRefusedError (422) for a household that
            # can't be copied, so require_copy_agreed, which takes the copy,
            # asks the request to agree to one (409) only once it is made.
            household_copy = (
                copy_household_into_year(content, year)
                if needs_copy_into_year(content, year)
                else None
            )
            require_copy_agreed(
                content,
                household_copy=household_copy,
                household_id=household_id,
                year=year,
                copy_into_year=link_input.copy_into_year,
            )
            return LinkRequest(
                user_id=owner_id,
                associations=LinkedAssociations(
                    user_report_id=user_report.id,
                    report_id=user_report.report_id,
                    user_household_id=user_household.id,
                    household_id=household_id,
                ),
                report=report,
                year=year,
                household_id=household_id,
                household_copy=household_copy,
            )

    def _household_in_year(
        self, request: LinkRequest, *, country_id: SupportedCountryId
    ) -> UUID:
        """Step (2a): return the household to calculate, storing its copy if needed.

        An identical copy already stored is shared. Raise
        HouseholdCopyRefusedError when the households service refuses the
        copy.
        """
        if request.household_copy is None:
            return request.household_id
        return store_household_copy(
            self._households,
            request.household_copy,
            country_id=country_id,
            year=request.year,
        )

    def _store_link(
        self,
        request: LinkRequest,
        created: CreatedHouseholdReport,
        *,
        principal: AccountPrincipal,
        country_id: str,
    ) -> UserReportHouseholdCreation:
        """Step (3): insert the link while both associations still name the same.

        The principal is resolved again first, as both PATCHes' last
        transaction does, so a browser's user is held (FOR SHARE) until the
        link commits and signing in can't move its associations meanwhile.
        A change to the principal's user while the household report was
        created is answered as follows:

        - A browser that signed in to an account with no user yet, so that
          its user became the account's user, is refused while the
          principal is resolved (StandardUserRequiresSignInError, 401).
        - A signed-in account that was deleted resolves to a new user,
          which owns no such user-report association
          (UserReportNotFoundError from require_same_link_owner, 404).
        - A browser merged into an account that already had a user, which
          moved its associations to that user and deleted its user, or a
          browser that deleted its own account, resolves to its user
          inserted again under the same ID, which owns neither
          association: UserReportNotFoundError (404) once the
          user-household association isn't found
          (_lock_user_household_to_link).

        The user-household association is locked next (FOR SHARE), then the
        user-report association (FOR UPDATE): signing in moves a browser's
        associations in that order, so the two can't wait on each other. A
        user-household association deleted alone is refused with
        AssociationLinkNotFoundError (422). A link an identical concurrent
        request stored first is returned with ``created`` False.
        """
        associations = request.associations
        with self._database_session.transaction() as session:
            require_same_link_owner(
                resolve_principal_user_in_session(
                    session, principal, country_id=country_id
                ).user_id,
                requested_owner_id=request.user_id,
                user_report_id=associations.user_report_id,
            )
            user_household = _lock_user_household_to_link(
                session, request, country_id=country_id
            )
            user_report = require_user_report(
                lock_owned_user_report_row(
                    session,
                    owner=request.user_id,
                    country_id=country_id,
                    association_id=associations.user_report_id,
                ),
                association_id=associations.user_report_id,
            )
            require_associations_unchanged(
                associations, user_report=user_report, user_household=user_household
            )
            inserted_id = link_creates.create_link_row(
                session,
                UserReportHouseholdToStore(
                    user_report_id=user_report.id,
                    user_household_id=user_household.id,
                    user_id=request.user_id,
                    country_id=country_id,
                    year=request.year,
                    report_id=created.report_id,
                    current_run_id=created.run_id,
                ),
            )
            stored = require_stored_link(
                link_reads.read_link_row(
                    session,
                    user_report_id=user_report.id,
                    user_household_id=user_household.id,
                    year=request.year,
                ),
                user_report_id=user_report.id,
                user_household_id=user_household.id,
            )
            return UserReportHouseholdCreation(
                item=_link_read(session, stored), created=inserted_id is not None
            )
