"""What the MCP server's tools answer.

The SDK turns each tool's return type into the tool's output schema and sends
the value both as structured content and as JSON text. A list answers at
most :data:`TOOL_PAGE_SIZE` items; ``next_offset`` is the ``offset`` that
reads the next page, or null when there is none.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from policyengine_api.services.v2.metadata.types import (
    MetadataParameterSummary,
    MetadataVariable,
)

TOOL_PAGE_SIZE = 100
MAXIMUM_SEARCH_TEXT_LENGTH = 200

CountryArgument = Annotated[
    Literal["us", "uk"],
    Field(description="The country: us or uk."),
]
OffsetArgument = Annotated[
    int,
    Field(
        ge=0,
        description="How many items to skip: 0, or a list's next_offset.",
    ),
]
SearchTextArgument = Annotated[
    str,
    Field(
        min_length=1,
        max_length=MAXIMUM_SEARCH_TEXT_LENGTH,
        description="Text to find in a name, label or description, ignoring case.",
    ),
]


class McpToolModel(BaseModel):
    """Base for tool answers; a tool never adds a field its schema leaves out."""

    model_config = ConfigDict(extra="forbid")


class SavedReportSummary(McpToolModel):
    """One of the person's saved reports: a user-report association.

    ``id`` is the association's ID, the one in the report's link; ``report_id``
    is the report it saves, null for a report saved in the older system
    (``older_system``), which this server can't read. ``current_run_id`` is
    the run the report's page shows.
    """

    id: UUID
    name: str | None
    description: str | None
    report_id: UUID | None
    budget_window_years: int | None
    current_run_id: UUID | None
    last_run_at: datetime | None
    archived: bool
    created_at: datetime
    older_system: bool
    link: str


class SavedReportPage(McpToolModel):
    """One page of the person's saved reports, in the order the app lists them."""

    items: list[SavedReportSummary]
    next_offset: int | None


class ReportRunSummary(McpToolModel):
    """The run a saved report shows, and the .py version it ran on.

    ``status`` is ``pending``, ``running``, ``succeeded`` or ``failed``.
    ``policyengine_version`` is null only for a budget-window run with no year.
    """

    id: UUID
    status: str
    policyengine_version: str | None


class AreaCounts(McpToolModel):
    """How many areas an economy result's left-out area lists held."""

    constituencies: int
    local_authorities: int
    congressional_districts: int


class HouseholdValue(McpToolModel):
    """One variable's value for one person or group in one period.

    ``group`` is the collection, such as ``people`` or ``tax_units``, and
    ``member`` the person's or group's name in it. ``reform`` is null for a
    report of the baseline alone.
    """

    group: str
    member: str
    variable: str
    period: str
    baseline: JsonValue
    reform: JsonValue


class HouseholdReportOutcome(McpToolModel):
    """A household report's net income, and each value the reform changes."""

    household_net_income: list[HouseholdValue]
    changed_values: list[HouseholdValue]


class SavedReportDetail(McpToolModel):
    """One saved report, with the result of the run its page shows.

    ``kind`` is ``economy``, ``household`` or ``budget_window``, null for a
    report saved in the older system. ``run`` is null for a report with no
    run, and every result is null until that run has succeeded. An economy
    report's ``result`` leaves out its constituency, local authority and
    congressional district lists, which ``area_counts`` counts; a budget
    window's is its result as the app reads it. A household report has
    ``household_result`` instead.
    """

    saved_report: SavedReportSummary
    kind: Literal["economy", "household", "budget_window"] | None
    run: ReportRunSummary | None
    result: dict[str, JsonValue] | None
    area_counts: AreaCounts | None
    household_result: HouseholdReportOutcome | None


class SavedReformSummary(McpToolModel):
    """One of the person's saved reforms: a user-policy association.

    ``policy_id`` is the policy it saves, null for a reform saved in the
    older system (``older_system``), which this server can't read.
    """

    id: UUID
    name: str | None
    description: str | None
    policy_id: UUID | None
    archived: bool
    created_at: datetime
    older_system: bool


class SavedReformPage(McpToolModel):
    """One page of the person's saved reforms, in the order the app lists them."""

    items: list[SavedReformSummary]
    next_offset: int | None


class ReformParameterValue(McpToolModel):
    """A value the reform gives a parameter from ``start_date``.

    A null ``end_date`` means the value has no end.
    """

    parameter_name: str
    value: JsonValue
    start_date: datetime
    end_date: datetime | None


class SavedReformDetail(McpToolModel):
    """One saved reform, with the parameter values it sets, by period."""

    saved_reform: SavedReformSummary
    parameter_values: list[ReformParameterValue]


class SavedHouseholdSummary(McpToolModel):
    """One of the person's saved households: a user-household association.

    ``household_id`` is the household it saves, null for a household saved in
    the older system (``older_system``), which this server can't read.
    """

    id: UUID
    name: str | None
    description: str | None
    household_id: UUID | None
    archived: bool
    created_at: datetime
    older_system: bool
    link: str


class SavedHouseholdPage(McpToolModel):
    """One page of the person's saved households, in the order the app lists them."""

    items: list[SavedHouseholdSummary]
    next_offset: int | None


class SavedHouseholdDetail(McpToolModel):
    """One saved household: its people, its groups and their input values.

    ``people`` lists each person with the group of each collection they
    belong to; ``groups`` lists each collection's groups. ``spm`` is the US
    SPM selection, when the household makes one.
    """

    saved_household: SavedHouseholdSummary
    default_year: int | None
    people: list[dict[str, JsonValue]]
    groups: dict[str, list[dict[str, JsonValue]]]
    spm: dict[str, JsonValue] | None


class ParameterSearchPage(McpToolModel):
    """One page of the parameters that match, in name order.

    ``policyengine_version`` is the .py version whose catalog was read: the
    one API v1 runs.
    """

    policyengine_version: str
    items: list[MetadataParameterSummary]
    next_offset: int | None


class VariableSearchPage(McpToolModel):
    """One page of the variables that match, in name order.

    ``policyengine_version`` is the .py version whose catalog was read: the
    one API v1 runs.
    """

    policyengine_version: str
    items: list[MetadataVariable]
    next_offset: int | None
