"""Link user-household associations to a society-wide user-report association.

A link is one of the owner's user-household associations, one year of their
user-report association naming an economy report or a budget window, and the
household report calculated for it: the household, or its copy into that
year, under the society-wide report's baseline and reform policies and
dynamics. Linking runs in three steps, so no transaction stays open while
the simulation service works: (1) one transaction reads and checks both
associations, the report and the household; (2) outside any transaction, a
copy into the year is stored through the households service and the
household report is created through the report service; (3) one
transaction locks both associations, checks that they still name what step
(1) read, and inserts the link.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.services.v2.households.types import (
    NativeHouseholdCreationInput,
)
from policyengine_api.services.v2.identity.services import (
    resolve_principal_user_for_read_in_session,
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
from policyengine_api.services.v2.user_report_households.transformations import (
    copy_household_into_year,
    household_report_creation_input,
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
    created_household_report,
    link_household_id,
    link_year,
    report_baseline,
    require_associations_unchanged,
    require_copy_agreed,
    require_household,
    require_link,
    require_run_of_link_report,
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
        LinkedReport,
        UserReportHouseholdCreateFields,
        UserReportHouseholdRead,
        UserReportHouseholdUpdateInput,
    )
    from policyengine_api.supported_countries import SupportedCountryId


def create_household_report(  # noqa: PLR0913  # the report service, then each field the household report takes
    reports: HouseholdReportCreator,
    *,
    requester: AccountPrincipal,
    country_id: SupportedCountryId,
    household_id: UUID,
    report: LinkedReport,
    variables: list[str] | None,
) -> CreatedHouseholdReport:
    """Create the household report of a household under a society-wide report.

    Each side takes the policy and dynamic of the report's simulation on that
    side, the reform none when the report has no reform simulation, and the
    household report calculates ``variables`` (None: every variable). It is
    created through ``reports`` for ``requester``, so the run is recorded as
    their request, and the simulation service joins an identical stored
    report and run. It opens no session: call it outside any transaction.
    Raise the report service's errors, UserReportHouseholdConflictError for
    a report without a baseline simulation, and HouseholdReportMismatchError
    when the answer is not a household report with a run.
    """
    return created_household_report(
        reports.create_report(
            household_report_creation_input(
                country_id=country_id,
                household_id=household_id,
                baseline=report_baseline(report),
                reform=report.reform,
                variables=variables,
            ),
            requester=requester,
        )
    )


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
            user_id=owner.user_id,
            country_id=country_id,
            association_id=user_report_id,
        ),
        association_id=user_report_id,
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
        and dynamics, and the link names it and its run. Raise
        UserReportNotFoundError (no such user-report association),
        AssociationLinkNotFoundError (no such user-household association),
        UserReportHouseholdConflictError (a report that isn't society-wide,
        an API v1 household, a year the report doesn't have, a household of
        another year without ``copy_into_year``, or an association changed
        while the report was created), HouseholdCopyRefusedError, and the
        report service's errors.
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
        return self._store_link(request, created, country_id=country_id)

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
            user_household = require_user_household_to_link(
                read_owned_user_household_row(
                    session,
                    user_id=user_report.user_id,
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
            require_copy_agreed(
                content,
                household_id=household_id,
                year=year,
                copy_into_year=link_input.copy_into_year,
            )
            return LinkRequest(
                user_id=user_report.user_id,
                associations=LinkedAssociations(
                    user_report_id=user_report.id,
                    report_id=user_report.report_id,
                    user_household_id=user_household.id,
                    household_id=household_id,
                ),
                report=report,
                year=year,
                household_id=household_id,
                household=content,
            )

    def _household_in_year(
        self, request: LinkRequest, *, country_id: SupportedCountryId
    ) -> UUID:
        """Step (2a): return the household to calculate, storing its copy if needed.

        An identical copy already stored is shared. Raise
        HouseholdCopyRefusedError when the household can't be copied.
        """
        if not needs_copy_into_year(request.household, request.year):
            return request.household_id
        copied = copy_household_into_year(request.household, request.year)
        return self._households.create_household(
            NativeHouseholdCreationInput(
                country_id=country_id,
                default_year=request.year,
                household_data=copied.household_data,
            )
        ).item.id

    def _store_link(
        self,
        request: LinkRequest,
        created: CreatedHouseholdReport,
        *,
        country_id: str,
    ) -> UserReportHouseholdCreation:
        """Step (3): insert the link while both associations still name the same.

        The user-household association is locked first (FOR SHARE), then the
        user-report association (FOR UPDATE): signing in moves a browser's
        associations in that order, so the two can't wait on each other. A
        link an identical concurrent request stored first is returned with
        ``created`` False.
        """
        associations = request.associations
        with self._database_session.transaction() as session:
            user_household = require_user_household_to_link(
                link_reads.lock_owned_user_household_row(
                    session,
                    user_id=request.user_id,
                    country_id=country_id,
                    association_id=associations.user_household_id,
                ),
                user_household_id=associations.user_household_id,
            )
            user_report = require_user_report(
                lock_owned_user_report_row(
                    session,
                    user_id=request.user_id,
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
