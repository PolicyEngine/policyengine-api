"""What the checks of a published page's cards are given and read."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from uuid import UUID

    from policyengine_api.data.v2.models import Report, ReportRun
    from policyengine_api.services.v2.published_reports.types import (
        CardCalculationRow,
    )


@dataclass(frozen=True)
class PageRun:
    """The run a page is to show, of the report its saved report names."""

    user_report_id: UUID
    report_id: UUID
    run_id: UUID


@dataclass(frozen=True)
class CardRows:
    """What one page's cards are checked against.

    ``page_report`` is the report the page shows. ``household_report_ids``
    are the household reports its cards may name. ``runs`` and
    ``calculations`` are the stored ones its cards name, by ID.
    """

    page_report: Report
    household_report_ids: Collection[UUID]
    runs: Mapping[UUID, ReportRun]
    calculations: Mapping[UUID, CardCalculationRow]
