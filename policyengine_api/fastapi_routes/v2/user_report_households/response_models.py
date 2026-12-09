"""Strict HTTP response models for the links of a user-report association."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

if TYPE_CHECKING:
    from collections.abc import Mapping

from policyengine_api.fastapi_routes.v2.errors_support import (
    V2ErrorResponse,
    V2UnknownVariablesErrorResponse,
)
from policyengine_api.fastapi_routes.v2.reports.response_models import (
    CreatedReportUnreadableResponse,
    ReportRunNotRecordedResponse,
    UnavailableAfterReportCreatedResponse,
)
from policyengine_api.fastapi_routes.v2.simulation_resources_support import (
    error_response,
)
from policyengine_api.fastapi_routes.v2.user_reports.response_models import (
    StrictUserReportAPIModel,
    UserReportSuccessResponse,
)

if TYPE_CHECKING:
    from policyengine_api.services.v2.user_report_households.types import (
        UserReportHouseholdRead,
    )


class UserReportHouseholdItem(StrictUserReportAPIModel):
    """One user-household association linked to a user-report association.

    ``year`` is the year the household is calculated in: the economy
    report's year, or one year of the budget window. ``report_id`` is the
    household report calculated for the link, which ``GET
    /v2/reports/{report_id}`` reads, and ``current_run_id`` the run of it the
    link shows. ``household_id`` is the household that report calculates:
    the user-household association's household, or its copy into ``year``.
    """

    id: UUID
    user_report_id: UUID
    user_household_id: UUID
    year: int
    report_id: UUID
    household_id: UUID
    current_run_id: UUID
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_read(cls, item: UserReportHouseholdRead) -> UserReportHouseholdItem:
        """Build the response item by validating the service read record's fields."""
        return cls.model_validate(item)


class UserReportHouseholdDetailResult(StrictUserReportAPIModel):
    """Result holding one link in ``item``."""

    item: UserReportHouseholdItem


class UserReportHouseholdListResult(StrictUserReportAPIModel):
    """Every link of the user-report association, in the order they were added."""

    items: list[UserReportHouseholdItem]


class UserReportHouseholdDetailResponse(
    UserReportSuccessResponse[UserReportHouseholdDetailResult]
):
    """Success response holding one link."""


class UserReportHouseholdListResponse(
    UserReportSuccessResponse[UserReportHouseholdListResult]
):
    """Success response holding the links of a user-report association."""


NOT_FOUND = "The principal has no user-report association with this ID in the country"
# How adding a link answers, beyond the user routes' shared answers.
LINK_CREATE_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "model": UserReportHouseholdDetailResponse,
        "description": (
            "The user-household association was already linked for this year; "
            "the stored link is answered and nothing is created."
        ),
    },
    404: error_response(
        f"{NOT_FOUND}, or a policy, dynamic or household the household report "
        "names is not stored."
    ),
    409: error_response(
        "The user-report association names no economy report or budget "
        "window, or only an API v1 report; the user-household association "
        "names only an API v1 household; the year is not the economy report's "
        "or one of the budget window's; the household is of another year, can "
        "be copied into the link's year, and copy_into_year is not true (the "
        "message names both years); or either "
        "association was changed to name another record while the household "
        "report was created, and nothing was linked."
    ),
    413: error_response("The request body exceeds 1 MiB."),
    422: {
        "model": V2UnknownVariablesErrorResponse | V2ErrorResponse,
        "description": (
            "The request does not match the schema; the principal has no "
            "user-household association with this ID in the country; the "
            "household can't be copied into the year (inputs for more than one "
            "year, or a value set by a period other than a year or ETERNITY), "
            "whether or not copy_into_year is sent, or the households service "
            "refuses the copy (the message says why); "
            "the household report lists variables the running catalog version "
            "does not have (code unknown_variables); or the simulation service "
            "can't run the household report."
        ),
    },
    502: {
        "model": V2ErrorResponse | CreatedReportUnreadableResponse,
        "description": (
            "The simulation service failed, or its answer was lost or can't be "
            "read; or it created the household report, which can't be read "
            "back: the answer gives its report_id and run_id, and nothing was "
            "linked."
        ),
    },
    503: {
        "model": V2ErrorResponse
        | UnavailableAfterReportCreatedResponse
        | ReportRunNotRecordedResponse,
        "description": (
            "The simulation service or the v2 database is unavailable, and "
            "nothing was linked. When the service created the household report "
            "and then failed its run, or the request for its run could not be "
            "recorded, the answer names the report (and run)."
        ),
    },
}
LINK_DETAIL_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: error_response(f"{NOT_FOUND}, or the association has no link with this ID."),
}
LINK_PATCH_RESPONSES: dict[int | str, dict[str, Any]] = {
    **LINK_DETAIL_RESPONSES,
    409: error_response("current_run_id is not a run of the link's household report."),
}


def link_move_responses(
    shared: Mapping[int | str, dict[str, Any]],
    *,
    conflict: str,
    unprocessable: str = "",
) -> dict[int | str, dict[str, Any]]:
    """Return how a PATCH that moves household links answers, by status.

    A user-report association's or user-household association's PATCH
    naming another record moves its links to household reports created as
    adding a link creates one. Each answer extends the user routes' answer
    in ``shared``; ``conflict`` says when moving the links answers 409, and
    ``unprocessable`` when else, if ever, it answers 422.
    """
    unprocessable_parts = (
        shared[422]["description"],
        unprocessable,
        "Or the household report a link moves to lists variables the running "
        "catalog version does not have (code unknown_variables), or the "
        "simulation service can't run it. Nothing was changed.",
    )
    return {
        404: error_response(
            f"{shared[404]['description']} Or a policy, dynamic or household "
            "the household report a link moves to names is not stored, and "
            "nothing was changed."
        ),
        409: error_response(f"{shared[409]['description']} {conflict}"),
        422: {
            "model": V2UnknownVariablesErrorResponse | V2ErrorResponse,
            "description": " ".join(part for part in unprocessable_parts if part),
        },
        502: {
            "model": V2ErrorResponse | CreatedReportUnreadableResponse,
            "description": (
                "The simulation service failed, or its answer was lost or can't "
                "be read, while it created the household report a link moves "
                "to; or it created that household report, which can't be read "
                "back: the answer gives its report_id and run_id. Nothing was "
                "changed."
            ),
        },
        503: {
            "model": V2ErrorResponse
            | UnavailableAfterReportCreatedResponse
            | ReportRunNotRecordedResponse,
            "description": (
                f"{shared[503]['description']} Or the simulation service or the "
                "v2 database is unavailable while the household report a link "
                "moves to is created, and nothing was changed. When the service "
                "created that household report and then failed its run, or the "
                "request for its run could not be recorded, the answer names the "
                "report (and run)."
            ),
        },
    }
