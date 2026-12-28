"""Check that a page's cards show only households, runs and charts of its report.

The IDs a card names are inside the page's JSON content, where no foreign
key holds them, so each write of the content checks them first, inside its
own transaction.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.services.v2.published_reports.card_checks.types import CardRows
from policyengine_api.services.v2.published_reports.database_connectors import (
    reads as publication_reads,
)
from policyengine_api.services.v2.published_reports.transformations import (
    household_cards,
)
from policyengine_api.services.v2.published_reports.validators import (
    require_chart_calculations,
    require_household_on_report,
    require_household_report_page,
    require_report_row,
    require_succeeded_run,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.services.v2.published_reports.card_checks.types import (
        PageRun,
    )
    from policyengine_api.services.v2.published_reports.types import (
        CardChart,
        MarkdownBlock,
        OutputBlock,
    )


def _chart_calculation_ids(chart: CardChart) -> list[UUID]:
    """Return the calculations a chart names, of every side it has."""
    return [
        calculation_id
        for sides in (chart.across_earnings, chart.at_own_earnings)
        if sides is not None
        for calculation_id in (sides.baseline, sides.reform)
        if calculation_id is not None
    ]


def _household_report_ids(cards: Sequence[OutputBlock]) -> set[UUID]:
    """Return the household reports the cards name."""
    return {card.household.report_id for card in cards if card.household is not None}


def _require_card(card: OutputBlock, *, page: PageRun, rows: CardRows) -> None:
    """Raise the first refusal that applies to one card's household and chart."""
    if card.household is None:
        require_household_report_page(rows.page_report)
        report_id, run_id = page.report_id, page.run_id
    else:
        report_id, run_id = card.household.report_id, card.household.run_id
        require_household_on_report(
            report_id, household_report_ids=rows.household_report_ids
        )
    run = rows.runs.get(run_id)
    if run is not None and run.report_id != report_id:
        run = None
    require_succeeded_run(
        None if run is None else run.status, report_id=report_id, run_id=run_id
    )
    if run is not None and card.chart is not None:
        require_chart_calculations(card.chart, run, rows.calculations)


def require_cards(
    session: Session,
    page: PageRun,
    *,
    content: Sequence[MarkdownBlock | OutputBlock],
    stored: Sequence[MarkdownBlock | OutputBlock] = (),
) -> None:
    """Check every household and chart of the content a page is to show.

    ``stored`` is the content the page has now, none for a page being
    published. A card's household must be on the saved report now, or in the
    stored content: the page keeps a household that was taken off the report.
    Its run must be a succeeded run of its household report, and a chart's
    calculations succeeded ones of that run. A chart without a household is of
    the page's own run, which only a household report's page may show. Content
    without a household or a chart is not checked, and reads nothing.

    Raise PublicationHouseholdNotFoundError, PublicationRunNotFoundError,
    PublicationRunNotSucceededError, PublicationCalculationNotFoundError,
    PublicationCalculationUnusableError or
    PublicationChartHouseholdMissingError for the first card refused.
    """
    cards = household_cards(content)
    if not cards:
        return
    rows = CardRows(
        page_report=require_report_row(
            publication_reads.read_report_row(session, report_id=page.report_id),
            report_id=page.report_id,
        ),
        household_report_ids=publication_reads.read_linked_household_report_ids(
            session, user_report_id=page.user_report_id
        )
        | _household_report_ids(household_cards(stored)),
        runs=publication_reads.read_report_runs(
            session,
            run_ids=[
                page.run_id if card.household is None else card.household.run_id
                for card in cards
            ],
        ),
        calculations=publication_reads.read_card_calculations(
            session,
            calculation_ids=[
                calculation_id
                for card in cards
                if card.chart is not None
                for calculation_id in _chart_calculation_ids(card.chart)
            ],
        ),
    )
    for card in cards:
        _require_card(card, page=page, rows=rows)
