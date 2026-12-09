"""Household reports and household copies created for household links.

Adding a link, and moving links with the association a PATCH changes,
create a household report, sometimes of a household's copy into the link's
year. Neither opens a session: both are called outside any transaction.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import ValidationError

from policyengine_api.services.v2.households.types import (
    NativeHouseholdCreationInput,
)
from policyengine_api.services.v2.households.validators import (
    HouseholdValidationError,
)
from policyengine_api.services.v2.user_report_households.transformations import (
    household_report_creation_input,
)
from policyengine_api.services.v2.user_report_households.types import (
    HouseholdCopyRefusedError,
)
from policyengine_api.services.v2.user_report_households.validators import (
    created_household_report,
    report_baseline,
)

if TYPE_CHECKING:
    from uuid import UUID

    from policyengine_api.services.v2.identity.types import AccountPrincipal
    from policyengine_api.services.v2.user_report_households.types import (
        CreatedHouseholdReport,
        HouseholdContent,
        HouseholdCopyStore,
        HouseholdReportCreator,
        LinkedReport,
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


def store_household_copy(
    households: HouseholdCopyStore,
    copy: HouseholdContent,
    *,
    country_id: SupportedCountryId,
    year: int,
) -> UUID:
    """Store a household's copy into ``year`` and return its ID.

    An identical copy already stored is shared. It opens no session: call it
    outside any transaction. Raise HouseholdCopyRefusedError, with the
    reason, when the copy fails the households service's validation of a
    household document or of its creation input.
    """
    refused = f"The household's copy into {year} can't be stored"
    try:
        household_input = NativeHouseholdCreationInput(
            country_id=country_id,
            default_year=year,
            household_data=copy.household_data,
        )
    except ValidationError as error:
        reasons = "; ".join(str(detail["msg"]) for detail in error.errors())
        msg = f"{refused}: {reasons}"
        raise HouseholdCopyRefusedError(msg) from error
    try:
        return households.create_household(household_input).item.id
    except HouseholdValidationError as error:
        msg = f"{refused}: {error}"
        raise HouseholdCopyRefusedError(msg) from error
