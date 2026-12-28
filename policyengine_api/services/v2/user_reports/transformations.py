"""Pure representation transformations for v2 user-report operations."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from policyengine_api.services.v2.identity.types import TeamReportPrincipal
from policyengine_api.services.v2.user_reports.types import (
    SharedBaselineReformRead,
    SharedReportHouseholdRead,
    SharedUserReportRead,
    UserReportCreateFields,
    UserReportCreationInput,
    UserReportPage,
    UserReportRead,
    UserReportUpdateInput,
    indexed_growth_settings,
    stored_growth_settings,
    stored_validation,
)

if TYPE_CHECKING:
    from uuid import UUID

    from policyengine_api.data.v2.models import (
        UserPolicy,
        UserReportAssociation,
        UserReportUserHousehold,
    )
    from policyengine_api.services.v2.identity.types import UserReportOwner


def current_run_id(association: UserReportAssociation) -> UUID | None:
    """Return the run the saved report's page shows, from whichever column holds it."""
    if association.current_report_run_id is not None:
        return association.current_report_run_id
    return association.current_budget_window_run_id


def current_run_columns(
    run_id: UUID | None, *, budget_window: bool
) -> dict[str, UUID | None]:
    """Return both current-run columns for ``run_id``, which one holds it.

    A budget window's run is a budget-window run; any other report's is a
    report run. A None ``run_id`` clears both.
    """
    return {
        "current_report_run_id": None if budget_window else run_id,
        "current_budget_window_run_id": run_id if budget_window else None,
    }


def user_report_read(association: UserReportAssociation) -> UserReportRead:
    """Convert a stored association row to the service's read model."""
    return UserReportRead(
        id=association.id,
        country_id=association.country_id,
        user_id=association.user_id,
        report_id=association.report_id,
        legacy_report_id=association.legacy_report_id,
        name=association.name,
        description=association.description,
        user_policy_id=association.user_policy_id,
        baseline_user_policy_id=association.baseline_user_policy_id,
        source_note=association.source_note,
        provisions=indexed_growth_settings(association.provisions),
        validation=association.validation,
        budget_window_years=association.budget_window_years,
        last_run_at=association.last_run_at,
        current_run_id=current_run_id(association),
        owner_chooses_run=association.owner_chooses_run,
        copied_from_user_report_id=association.copied_from_user_report_id,
        archived=association.archived,
        show_households=association.show_households,
        created_at=association.created_at,
        updated_at=association.updated_at,
    )


def shared_report_household_read(
    link: UserReportUserHousehold, *, name: str | None, household_id: UUID
) -> SharedReportHouseholdRead:
    """Return a household link as the link's reader sees it, without the owner's IDs.

    ``name`` is the link's user-household association's name, and
    ``household_id`` the household its household report calculates.
    """
    return SharedReportHouseholdRead(
        id=link.id,
        name=name,
        year=link.year,
        report_id=link.report_id,
        household_id=household_id,
        current_run_id=link.current_report_run_id,
    )


def shared_user_report_read(
    association: UserReportAssociation,
    *,
    baseline_reform: UserPolicy | None,
    households: tuple[SharedReportHouseholdRead, ...] = (),
) -> SharedUserReportRead:
    """Build the view of a saved report that anyone holding its link may read.

    The owner, the description and the saved-reform IDs are left out;
    ``baseline_reform`` is the saved reform the report was compared with, which
    the view names, or None. ``households`` are the user-report association's
    household links its reader may see, in the order they were added; a
    caller that shows none leaves them out.
    """
    return SharedUserReportRead(
        id=association.id,
        country_id=association.country_id,
        report_id=association.report_id,
        legacy_report_id=association.legacy_report_id,
        name=association.name,
        source_note=association.source_note,
        provisions=indexed_growth_settings(association.provisions),
        validation=association.validation,
        budget_window_years=association.budget_window_years,
        baseline_reform=(
            None
            if baseline_reform is None
            else SharedBaselineReformRead(name=baseline_reform.name)
        ),
        last_run_at=association.last_run_at,
        current_run_id=current_run_id(association),
        owner_chooses_run=association.owner_chooses_run,
        archived=association.archived,
        created_at=association.created_at,
        updated_at=association.updated_at,
        households=households,
    )


def user_report_page(
    rows: list[UserReportAssociation],
    *,
    offset: int,
    limit: int,
) -> UserReportPage:
    """Build a page from up to ``limit + 1`` rows.

    The extra row is not returned; it only sets ``has_more``.
    """
    return UserReportPage(
        items=tuple(user_report_read(row) for row in rows[:limit]),
        offset=offset,
        limit=limit,
        has_more=len(rows) > limit,
    )


def owned_user_report_input(
    fields: UserReportCreateFields,
    *,
    owner: UserReportOwner,
    owner_chooses_run: bool,
) -> UserReportCreationInput:
    """Add the resolved owner and serialize the growth settings and validation.

    A team report has no user and records the client ID of the server that
    created it. ``owner_chooses_run`` is what the service decided for the new
    association (``V2UserReportService.create_user_report``).

    The current run is left out: the service stores it in the column for its
    report's kind (``current_run_columns``).
    """
    user_id: UUID | None = None
    created_by_client_id: str | None = None
    if isinstance(owner, TeamReportPrincipal):
        created_by_client_id = owner.client_id
    else:
        user_id = owner
    return UserReportCreationInput(
        **fields.model_dump(exclude={"provisions", "validation", "current_run_id"}),
        provisions=stored_growth_settings(fields.provisions),
        validation=stored_validation(fields.validation),
        user_id=user_id,
        created_by_client_id=created_by_client_id,
        owner_chooses_run=owner_chooses_run,
    )


def user_report_update_values(
    association_input: UserReportUpdateInput,
) -> dict[str, Any]:
    """Return explicitly supplied fields with JSON documents normalized.

    The current run is left out: the service stores it in the column for its
    report's kind (``current_run_columns``).
    """
    values = association_input.model_dump(
        exclude_unset=True,
        exclude={"provisions", "validation", "current_run_id"},
    )
    if "provisions" in association_input.model_fields_set:
        values["provisions"] = stored_growth_settings(association_input.provisions)
    if "validation" in association_input.model_fields_set:
        values["validation"] = stored_validation(association_input.validation)
    return values
