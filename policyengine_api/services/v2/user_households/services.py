"""Application services for native v2 user-household associations.

The owner always comes from the verified session principal: a signed-in user
or a signed-out browser. Reads never provision a browser's unauthenticated
user; one that does not exist yet owns no records.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.services.v2.identity.services import (
    resolve_principal_user_for_read_in_session,
    resolve_principal_user_in_session,
)
from policyengine_api.services.v2.user_households.database_connectors.creates import (
    create_user_household,
)
from policyengine_api.services.v2.user_households.database_connectors.deletes import (
    delete_user_household,
)
from policyengine_api.services.v2.user_households.database_connectors.reads import (
    read_all_user_household_rows,
    read_household_for_association,
    read_owned_user_household_row,
    read_user_household_rows,
)
from policyengine_api.services.v2.user_households.database_connectors.updates import (
    update_user_household,
)
from policyengine_api.services.v2.user_households.transformations import (
    owned_user_household_input,
    user_household_page,
    user_household_read,
)
from policyengine_api.services.v2.user_households.types import (
    UserHouseholdFilter,
    UserHouseholdListing,
)
from policyengine_api.services.v2.user_households.validators import (
    require_user_household,
    validate_association_household,
)
from policyengine_api.services.v2.user_report_households.moves.services import (
    LinkMoveService,
    move_household_links,
    read_household_moves,
)

if TYPE_CHECKING:
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.data.v2.models import UserHouseholdAssociation
    from policyengine_api.services.v2.identity.types import AccountPrincipal
    from policyengine_api.services.v2.user_households.database_session import (
        UserHouseholdDatabaseSession,
    )
    from policyengine_api.services.v2.user_households.types import (
        UserHouseholdCreateFields,
        UserHouseholdPage,
        UserHouseholdRead,
        UserHouseholdUpdateInput,
    )
    from policyengine_api.services.v2.user_report_households.types import (
        HouseholdCopyStore,
        HouseholdReportCreator,
    )
    from policyengine_api.supported_countries import SupportedCountryId


def read_owned_user_household(
    session: Session,
    *,
    user_id: UUID | None,
    country_id: str,
    association_id: UUID,
    lock: bool = False,
) -> UserHouseholdAssociation:
    """``user_id`` is None for an unauthenticated user that owns nothing yet.

    With ``lock``, the row is locked (FOR UPDATE) until the transaction ends.
    """
    return require_user_household(
        None
        if user_id is None
        else read_owned_user_household_row(
            session,
            user_id=user_id,
            country_id=country_id,
            association_id=association_id,
            lock=lock,
        ),
        association_id=association_id,
    )


def require_household_to_save(
    session: Session, *, country_id: str, household_id: UUID
) -> None:
    """Check that the household exists and is in the association's country."""
    validate_association_household(
        country_id=country_id,
        household_id=household_id,
        household=read_household_for_association(session, household_id),
    )


def read_all_user_households(
    session: Session, *, user_id: UUID
) -> tuple[UserHouseholdRead, ...]:
    """Return every household association owned by a user, across countries."""
    return tuple(
        user_household_read(row)
        for row in read_all_user_household_rows(session, user_id=user_id)
    )


class V2UserHouseholdService:
    """Sequence owner-scoped association operations through explicit sessions."""

    def __init__(
        self,
        database_session: UserHouseholdDatabaseSession,
        *,
        reports: HouseholdReportCreator | None = None,
        households: HouseholdCopyStore | None = None,
    ) -> None:
        """Open sessions through ``database_session``.

        When an update names another household, the association's household
        links move to household reports created through ``reports``, of the
        household or of its copy into a link's year, stored through
        ``households``; without them, that update raises
        LinkMoveUnavailableError.
        """
        self._database_session = database_session
        self._link_moves = LinkMoveService(reports=reports, households=households)

    def create_user_household(
        self,
        *,
        principal: AccountPrincipal,
        association_input: UserHouseholdCreateFields,
    ) -> UserHouseholdRead:
        """Save a household for the principal, provisioning their v2 user if needed.

        The ``household_id`` must exist in this country
        (AssociationHouseholdNotFoundError or AssociationCountryConflictError).
        """
        with self._database_session.transaction() as session:
            owner = resolve_principal_user_in_session(
                session,
                principal,
                country_id=association_input.country_id,
            )
            require_household_to_save(
                session,
                country_id=association_input.country_id,
                household_id=association_input.household_id,
            )
            return user_household_read(
                create_user_household(
                    session,
                    owned_user_household_input(
                        association_input, user_id=owner.user_id
                    ),
                )
            )

    def get_user_household(
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        association_id: UUID,
    ) -> UserHouseholdRead:
        """Return the principal's association in this country.

        Raise UserHouseholdNotFoundError when it is absent or another user's. A
        signed-out browser that has not saved anything yet owns nothing.
        """
        with self._database_session.transaction() as session:
            owner = resolve_principal_user_for_read_in_session(
                session, principal, country_id=country_id
            )
            return user_household_read(
                read_owned_user_household(
                    session,
                    user_id=None if owner is None else owner.user_id,
                    country_id=country_id,
                    association_id=association_id,
                )
            )

    def list_user_households(
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        household_filter: UserHouseholdFilter | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> UserHouseholdPage:
        """Return a page of the principal's associations in this country.

        ``household_filter`` narrows it to one household. A signed-out browser
        that has not saved anything yet gets an empty page.
        """
        selected = (
            household_filter if household_filter is not None else UserHouseholdFilter()
        )
        with self._database_session.transaction() as session:
            owner = resolve_principal_user_for_read_in_session(
                session, principal, country_id=country_id
            )
            if owner is None:
                return user_household_page([], offset=offset, limit=limit)
            rows = read_user_household_rows(
                session,
                UserHouseholdListing(
                    country_id=country_id,
                    user_id=owner.user_id,
                    household_id=selected.household_id,
                    legacy_household_id=selected.legacy_household_id,
                    offset=offset,
                    limit=limit,
                ),
            )
            return user_household_page(rows, offset=offset, limit=limit)

    def patch_user_household(
        self,
        *,
        principal: AccountPrincipal,
        country_id: SupportedCountryId,
        association_id: UUID,
        association_input: UserHouseholdUpdateInput,
    ) -> UserHouseholdRead:
        """Update the supplied fields of the principal's association in this country.

        The association keeps its id, owner, country and creation time. A
        supplied ``household_id`` must exist in this country
        (AssociationHouseholdNotFoundError or AssociationCountryConflictError)
        and clears the v1 reference. Raise UserHouseholdNotFoundError when the
        association is not the principal's.

        An update naming another household moves the association's household
        links with it, each to a household report of that household, or of
        its copy into the link's year, under the link's report, created
        through the simulation service between two transactions
        (``moves.services``). The association is locked (FOR UPDATE) by any
        update naming a household, so a link can't be added while it
        changes. Raise UserReportHouseholdConflictError, changing nothing,
        when the association, its links or their user-report associations
        changed while the household reports were created;
        HouseholdCopyRefusedError when the household can't be copied into a
        link's year; and the report service's errors.
        """
        household_id = association_input.household_id
        with self._database_session.transaction() as session:
            owner = resolve_principal_user_in_session(
                session, principal, country_id=country_id
            )
            association = read_owned_user_household(
                session,
                user_id=owner.user_id,
                country_id=country_id,
                association_id=association_id,
                lock=household_id is not None,
            )
            if household_id is not None:
                require_household_to_save(
                    session, country_id=country_id, household_id=household_id
                )
            planned = (
                None
                if household_id is None or household_id == association.household_id
                else read_household_moves(
                    session,
                    user_household=association,
                    household_id=household_id,
                )
            )
            if planned is None:
                return user_household_read(
                    update_user_household(session, association, association_input)
                )
        moved = self._link_moves.create_household_reports(
            planned.moves,
            copies=planned.copies,
            requester=principal,
            country_id=country_id,
        )
        with self._database_session.transaction() as session:
            owner = resolve_principal_user_in_session(
                session, principal, country_id=country_id
            )
            association = read_owned_user_household(
                session,
                user_id=owner.user_id,
                country_id=country_id,
                association_id=association_id,
                lock=True,
            )
            require_household_to_save(
                session,
                country_id=country_id,
                household_id=planned.new_household_id,
            )
            move_household_links(session, planned, moved, user_household=association)
            return user_household_read(
                update_user_household(session, association, association_input)
            )

    def delete_user_household(
        self,
        *,
        principal: AccountPrincipal,
        country_id: str,
        association_id: UUID,
    ) -> None:
        """Delete the principal's association, or raise UserHouseholdNotFoundError."""
        with self._database_session.transaction() as session:
            owner = resolve_principal_user_in_session(
                session, principal, country_id=country_id
            )
            delete_user_household(
                session,
                read_owned_user_household(
                    session,
                    user_id=owner.user_id,
                    country_id=country_id,
                    association_id=association_id,
                ),
            )
