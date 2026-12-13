"""Strict HTTP request models for the links of a user-report association."""

from policyengine_api.services.v2.user_report_households.types import (
    UserReportHouseholdCreateFields,
    UserReportHouseholdUpdateInput,
)


class UserReportHouseholdCreateRequest(UserReportHouseholdCreateFields):
    """The user-household association to link; the owner comes from the credential."""


class UserReportHouseholdPatchRequest(UserReportHouseholdUpdateInput):
    """The run of the link's household report that the link shows."""
