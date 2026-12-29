"""A published page's households, and charts of them across earnings.

A card of a society-wide report's page may name one of the households linked
to the saved report, by its household report and one of that report's runs,
and a chart of that run across earnings, by the calculations it draws. A
published household report's card may name a chart alone, of the page's own
run. Each write checks that all of it is the page's report's and has
succeeded. Each version keeps the household runs and charts it showed, while
the arrangement, the texts and the households' names serve every version.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select
from sqlmodel import col

from policyengine_api.data.v2.models import (
    HouseholdRunCalculation,
    PublishedReport,
    Report,
    ReportRun,
    ReportRunStatus,
    SimulationStatus,
    UserReportUserHousehold,
)
from policyengine_api.services.v2.associations.validators import (
    AssociationConflictError,
    AssociationNotFoundError,
)
from policyengine_api.services.v2.published_reports.types import (
    PublicationCreateInput,
    PublicationUpdateInput,
    PublicationVersionInput,
)
from tests.fixtures.database_sessions import sqlite_v2_sessions
from tests.unit.v2.published_report_support import (
    FINISHED_AT,
    output_block,
    publication_body,
    published_report_service,
    store_budget_window_run,
    store_report,
    store_report_run,
    store_saved_report,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from policyengine_api.services.v2.published_reports.types import (
        PublicationRead,
        PublishedReportRead,
    )
    from tests.unit.v2.published_report_support import SavedReportRows

CHART_CARD = "household_earnings_chart"
NET_INCOME_CARD = "household_net_income"
MARGINAL_TAX_RATE = "marginal_tax_rate"
EARNINGS_VARIATION = [
    [{"name": "employment_income", "count": 401, "min": 0, "max": 200_000}]
]


@pytest.fixture
def sessions() -> Iterator[sessionmaker[Session]]:
    with sqlite_v2_sessions() as session_factory:
        yield session_factory


@dataclass(frozen=True)
class HouseholdRun:
    """A run of a household report, and each side's simulation run."""

    report_id: UUID
    run_id: UUID
    baseline_run_id: UUID
    reform_run_id: UUID | None


def _store_household_run(
    sessions: sessionmaker[Session],
    report_id: UUID | None = None,
    *,
    status: ReportRunStatus = ReportRunStatus.SUCCEEDED,
    days_later: int = 0,
    with_reform: bool = True,
) -> HouseholdRun:
    """Store a run of the household report, or of a new one."""
    with sessions.begin() as session:
        if report_id is None:
            report = Report(
                country="us",
                type="household",
                tax_benefit_model_id=uuid4(),
                household_id=uuid4(),
                year=2026,
                inputs={},
            )
            session.add(report)
            session.flush()
            report_id = report.id
        run_id = store_report_run(
            session, report_id, status=status, days_later=days_later
        )
        run = session.get(ReportRun, run_id)
        assert run is not None
        if not with_reform:
            run.reform_simulation_run_id = None
        return HouseholdRun(
            report_id=report_id,
            run_id=run_id,
            baseline_run_id=run.baseline_simulation_run_id,
            reform_run_id=run.reform_simulation_run_id,
        )


def _link(
    sessions: sessionmaker[Session], saved: SavedReportRows, household: HouseholdRun
) -> None:
    """Put the household on the saved report, as its Household tab does."""
    with sessions.begin() as session:
        session.add(
            UserReportUserHousehold(
                user_report_id=saved.user_report_id,
                user_household_id=uuid4(),
                user_id=saved.user_id,
                country_id="us",
                year=2026,
                report_id=household.report_id,
                current_report_run_id=household.run_id,
            )
        )


def _take_off(
    sessions: sessionmaker[Session], saved: SavedReportRows, household: HouseholdRun
) -> None:
    """Take the household off the saved report."""
    with sessions.begin() as session:
        session.execute(
            delete(UserReportUserHousehold).where(
                col(UserReportUserHousehold.user_report_id) == saved.user_report_id,
                col(UserReportUserHousehold.report_id) == household.report_id,
            )
        )


def _store_calculation(
    sessions: sessionmaker[Session],
    simulation_run_id: UUID,
    *,
    axes: list[Any] | None = EARNINGS_VARIATION,
    status: SimulationStatus = SimulationStatus.SUCCEEDED,
    variable: str = MARGINAL_TAX_RATE,
) -> str:
    """Store an extra calculation of one side's run and return its ID as text.

    ``axes`` is None for one at the household's own earnings.
    """
    finished = status in {SimulationStatus.SUCCEEDED, SimulationStatus.FAILED}
    with sessions.begin() as session:
        calculation = HouseholdRunCalculation(
            simulation_run_id=simulation_run_id,
            simulation_id=uuid4(),
            variables=["employment_income", variable],
            axes=axes,
            key_version=1,
            calculation_key=hashlib.sha256(uuid4().bytes).hexdigest(),
            status=status,
            result={"status": "succeeded"}
            if status is SimulationStatus.SUCCEEDED
            else None,
            completed_at=FINISHED_AT if finished else None,
        )
        session.add(calculation)
        session.flush()
        return str(calculation.id)


def _sides(
    sessions: sessionmaker[Session], household: HouseholdRun, **columns: Any
) -> dict[str, str | None]:
    """Store a calculation of each side of the household's run."""
    return {
        "baseline": _store_calculation(sessions, household.baseline_run_id, **columns),
        "reform": None
        if household.reform_run_id is None
        else _store_calculation(sessions, household.reform_run_id, **columns),
    }


def _chart(sessions: sessionmaker[Session], household: HouseholdRun) -> dict[str, Any]:
    """Store the calculations of a marginal tax rate chart, and name them."""
    return {
        "variable": MARGINAL_TAX_RATE,
        "across_earnings": _sides(sessions, household),
        "at_own_earnings": _sides(sessions, household, axes=None),
    }


def _card(
    household: HouseholdRun,
    *,
    output: str = NET_INCOME_CARD,
    chart: dict[str, Any] | None = None,
    name: str = "Married couple, two children",
) -> dict[str, Any]:
    """Return a household's card as an author sends it and as it reads."""
    return output_block(
        output,
        household={
            "report_id": str(household.report_id),
            "run_id": str(household.run_id),
            "name": name,
        },
        chart=chart,
    )


def _store_society_report(
    sessions: sessionmaker[Session], *, budget_window_size: int | None = None
) -> tuple[SavedReportRows, UUID]:
    """Save a report of the economy, or of a budget window, with a succeeded run."""
    with sessions.begin() as session:
        report_id = store_report(session, budget_window_size=budget_window_size)
        saved = store_saved_report(session, report_id=report_id)
        if budget_window_size is None:
            return saved, store_report_run(session, report_id)
        return saved, store_budget_window_run(session, report_id)


def _society_report_with_household(
    sessions: sessionmaker[Session], *, budget_window_size: int | None = None
) -> tuple[SavedReportRows, UUID, HouseholdRun]:
    """Save a society-wide report with a succeeded run and a linked household."""
    saved, run_id = _store_society_report(
        sessions, budget_window_size=budget_window_size
    )
    household = _store_household_run(sessions)
    _link(sessions, saved, household)
    return saved, run_id, household


def _add_society_run(
    sessions: sessionmaker[Session], saved: SavedReportRows, *, days_later: int = 1
) -> UUID:
    assert saved.report_id is not None
    with sessions.begin() as session:
        return store_report_run(session, saved.report_id, days_later=days_later)


def _publish(
    sessions: sessionmaker[Session],
    saved: SavedReportRows,
    run_id: UUID,
    content: list[dict[str, Any]],
) -> PublicationRead:
    return published_report_service(sessions).publish_report(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
        publication_input=PublicationCreateInput.model_validate(
            publication_body(run_id, content=content, show_past_versions=True)
        ),
    )


def _edit(
    sessions: sessionmaker[Session],
    saved: SavedReportRows,
    content: list[dict[str, Any]],
) -> PublicationRead:
    return published_report_service(sessions).update_publication(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
        publication_input=PublicationUpdateInput.model_validate({"content": content}),
    )


def _move(
    sessions: sessionmaker[Session],
    saved: SavedReportRows,
    run_id: UUID,
    **content: list[dict[str, Any]],
) -> PublicationRead:
    return published_report_service(sessions).add_publication_version(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
        version_input=PublicationVersionInput.model_validate(
            {"run_id": str(run_id), **content}
        ),
    )


def _public_page(
    sessions: sessionmaker[Session],
    saved: SavedReportRows,
    run_id: UUID | None = None,
) -> PublishedReportRead:
    return published_report_service(sessions).get_published_report(
        country_id="us", user_report_id=saved.user_report_id, run_id=run_id
    )


def _shown(page: PublicationRead | PublishedReportRead) -> list[dict[str, Any]]:
    """Return a page's blocks as JSON shows them."""
    return [block.model_dump(mode="json") for block in page.content]


def _stored_rows(
    sessions: sessionmaker[Session], saved: SavedReportRows
) -> list[dict[str, Any]]:
    """Return the page's content as its row holds it."""
    with sessions() as session:
        return session.scalars(
            select(col(PublishedReport.content)).where(
                col(PublishedReport.user_report_id) == saved.user_report_id
            )
        ).one()


def test_a_page_shows_a_linked_household_and_its_chart(sessions) -> None:
    saved, run_id, household = _society_report_with_household(sessions)
    content = [
        output_block("budgetary_impact"),
        _card(household),
        _card(household, output=CHART_CARD, chart=_chart(sessions, household)),
    ]

    published = _publish(sessions, saved, run_id, content[:2])
    edited = _edit(sessions, saved, content)

    owner_read = published_report_service(sessions).get_publication(
        principal=saved.principal, country_id="us", user_report_id=saved.user_report_id
    )
    assert _shown(published) == content[:2]
    assert _shown(edited) == content
    assert _shown(owner_read) == content
    assert _shown(_public_page(sessions, saved)) == content


@pytest.mark.parametrize("with_reform", [True, False])
def test_a_household_report_page_shows_its_own_chart(sessions, with_reform) -> None:
    """A report without a reform has one side, so each ``reform`` is null."""
    household = _store_household_run(sessions, with_reform=with_reform)
    with sessions.begin() as session:
        saved = store_saved_report(session, report_id=household.report_id)
    content = [output_block(CHART_CARD, chart=_chart(sessions, household))]

    published = _publish(sessions, saved, household.run_id, content)

    assert _shown(published) == content
    assert _shown(_public_page(sessions, saved)) == content


def test_a_card_of_a_household_not_on_the_report_is_refused(sessions) -> None:
    """Nor may a published household report's card name its own report's household."""
    saved, run_id, _household = _society_report_with_household(sessions)
    _other, _other_run_id, others_household = _society_report_with_household(sessions)
    with sessions.begin() as session:
        saved_household_report = store_saved_report(
            session, report_id=others_household.report_id
        )
    refusal = f"Household report {others_household.report_id} isn't on this saved"

    with pytest.raises(AssociationNotFoundError, match=refusal):
        _publish(sessions, saved, run_id, [_card(others_household)])
    with pytest.raises(AssociationNotFoundError, match=refusal):
        _publish(
            sessions,
            saved_household_report,
            others_household.run_id,
            [_card(others_household)],
        )


def test_a_household_run_of_another_report_is_refused(sessions) -> None:
    saved, run_id, household = _society_report_with_household(sessions)
    other = _store_household_run(sessions)
    _link(sessions, saved, other)
    mixed = HouseholdRun(
        report_id=household.report_id,
        run_id=other.run_id,
        baseline_run_id=other.baseline_run_id,
        reform_run_id=other.reform_run_id,
    )

    with pytest.raises(
        AssociationNotFoundError,
        match=f"Report {household.report_id} has no run {other.run_id}",
    ):
        _publish(sessions, saved, run_id, [_card(mixed)])


@pytest.mark.parametrize(
    "status",
    [ReportRunStatus.PENDING, ReportRunStatus.RUNNING, ReportRunStatus.FAILED],
)
def test_a_household_run_that_has_not_succeeded_is_refused(sessions, status) -> None:
    saved, run_id, household = _society_report_with_household(sessions)
    newer = _store_household_run(
        sessions, household.report_id, status=status, days_later=1
    )

    with pytest.raises(
        AssociationConflictError, match=f"Run {newer.run_id} is {status.value}"
    ):
        _publish(sessions, saved, run_id, [_card(newer)])


@pytest.mark.parametrize(
    ("change", "error", "refusal"),
    [
        ("another run's", AssociationNotFoundError, "has no calculation"),
        ("no stored one", AssociationNotFoundError, "has no calculation"),
        ("the baseline's as the reform's", AssociationNotFoundError, "for its reform"),
        ("a pending one", AssociationConflictError, "it is pending"),
        ("a failed one", AssociationConflictError, "it is failed"),
        (
            "one of another variable",
            AssociationConflictError,
            "it doesn't calculate marginal_tax_rate",
        ),
        ("one at own earnings", AssociationConflictError, "it isn't across earnings"),
        ("own earnings across them", AssociationConflictError, "it has axes"),
        ("no reform's", AssociationConflictError, "names no calculation of its reform"),
    ],
)
def test_a_chart_is_refused_unless_its_calculations_are_its_runs(
    sessions, change: str, error: type[Exception], refusal: str
) -> None:
    """A chart's calculations are its household run's own, succeeded, and complete."""
    saved, run_id, household = _society_report_with_household(sessions)
    baseline_run_id = household.baseline_run_id
    chart = _chart(sessions, household)
    across = chart["across_earnings"]
    if change == "another run's":
        other = _store_household_run(sessions, household.report_id, days_later=1)
        across["baseline"] = _store_calculation(sessions, other.baseline_run_id)
    elif change == "no stored one":
        across["baseline"] = str(uuid4())
    elif change == "the baseline's as the reform's":
        across["reform"] = across["baseline"]
    elif change == "a pending one":
        across["baseline"] = _store_calculation(
            sessions, baseline_run_id, status=SimulationStatus.PENDING
        )
    elif change == "a failed one":
        across["baseline"] = _store_calculation(
            sessions, baseline_run_id, status=SimulationStatus.FAILED
        )
    elif change == "one of another variable":
        across["baseline"] = _store_calculation(
            sessions, baseline_run_id, variable="household_net_income"
        )
    elif change == "one at own earnings":
        across["baseline"] = chart["at_own_earnings"]["baseline"]
    elif change == "own earnings across them":
        chart["at_own_earnings"] = dict(across)
    else:
        across["reform"] = None

    with pytest.raises(error, match=refusal):
        _publish(
            sessions, saved, run_id, [_card(household, output=CHART_CARD, chart=chart)]
        )


def test_a_card_after_an_accepted_one_is_checked_too(sessions) -> None:
    saved, run_id, household = _society_report_with_household(sessions)
    not_linked = _store_household_run(sessions)

    with pytest.raises(
        AssociationNotFoundError, match=f"Household report {not_linked.report_id}"
    ):
        _publish(sessions, saved, run_id, [_card(household), _card(not_linked)])


@pytest.mark.parametrize(
    ("columns", "refusal"),
    [
        ({"status": SimulationStatus.PENDING}, "it is pending"),
        ({"variable": "household_net_income"}, "it doesn't calculate marginal_tax"),
    ],
)
@pytest.mark.parametrize("side", ["baseline", "reform"])
def test_a_charts_calculations_at_own_earnings_are_checked_too(
    sessions, side: str, columns: dict[str, Any], refusal: str
) -> None:
    saved, run_id, household = _society_report_with_household(sessions)
    chart = _chart(sessions, household)
    chart["at_own_earnings"][side] = _sides(sessions, household, axes=None, **columns)[
        side
    ]

    with pytest.raises(AssociationConflictError, match=refusal):
        _publish(
            sessions, saved, run_id, [_card(household, output=CHART_CARD, chart=chart)]
        )


def test_a_charts_calculations_at_own_earnings_are_its_runs(sessions) -> None:
    """Of both sides, as those across earnings are."""
    saved, run_id, household = _society_report_with_household(sessions)
    other = _store_household_run(sessions, household.report_id, days_later=1)
    chart = _chart(sessions, household)
    of_another_run = _sides(sessions, other, axes=None)
    without_reform = {**chart["at_own_earnings"], "reform": None}

    with pytest.raises(AssociationNotFoundError, match="has no calculation"):
        _publish(
            sessions,
            saved,
            run_id,
            [
                _card(
                    household,
                    output=CHART_CARD,
                    chart={**chart, "at_own_earnings": of_another_run},
                )
            ],
        )
    with pytest.raises(
        AssociationConflictError, match="names no calculation of its reform"
    ):
        _publish(
            sessions,
            saved,
            run_id,
            [
                _card(
                    household,
                    output=CHART_CARD,
                    chart={**chart, "at_own_earnings": without_reform},
                )
            ],
        )


@pytest.mark.parametrize(
    ("part", "refusal"),
    [
        ("across_earnings", "it isn't across earnings"),
        ("at_own_earnings", "it has axes"),
    ],
)
def test_a_calculation_with_an_empty_axes_list_fits_no_part_of_a_chart(
    sessions, part: str, refusal: str
) -> None:
    """It varies nothing, yet its values are lists, as with any axes."""
    saved, run_id, household = _society_report_with_household(sessions)
    chart = {
        **_chart(sessions, household),
        part: _sides(sessions, household, axes=[]),
    }

    with pytest.raises(AssociationConflictError, match=refusal):
        _publish(
            sessions, saved, run_id, [_card(household, output=CHART_CARD, chart=chart)]
        )


@pytest.mark.parametrize("budget_window_size", [None, 3])
def test_a_chart_without_a_household_is_refused_on_a_society_wide_report(
    sessions, budget_window_size
) -> None:
    """On a budget window's page too, where the household's own chart may show."""
    saved, run_id, household = _society_report_with_household(
        sessions, budget_window_size=budget_window_size
    )
    chart = _chart(sessions, household)
    of_the_household = [_card(household, output=CHART_CARD, chart=chart)]

    with pytest.raises(AssociationConflictError, match="must name its household"):
        _publish(sessions, saved, run_id, [output_block(CHART_CARD, chart=chart)])

    assert _shown(_publish(sessions, saved, run_id, of_the_household)) == (
        of_the_household
    )


def test_a_reforms_calculation_is_refused_for_a_run_without_a_reform(sessions) -> None:
    household = _store_household_run(sessions, with_reform=False)
    with sessions.begin() as session:
        saved = store_saved_report(session, report_id=household.report_id)
    chart = _chart(sessions, household)
    chart["across_earnings"]["reform"] = _store_calculation(sessions, uuid4())

    with pytest.raises(AssociationNotFoundError, match="has no calculation"):
        _publish(
            sessions,
            saved,
            household.run_id,
            [output_block(CHART_CARD, chart=chart)],
        )


def test_an_earlier_version_keeps_its_household_runs_and_charts(sessions) -> None:
    saved, run_id, household = _society_report_with_household(sessions)
    first = [
        output_block("budgetary_impact"),
        _card(household),
        _card(household, output=CHART_CARD, chart=_chart(sessions, household)),
    ]
    _publish(sessions, saved, run_id, first)
    newer_run_id = _add_society_run(sessions, saved)
    newer = _store_household_run(sessions, household.report_id, days_later=1)
    second = [
        _card(newer, output=CHART_CARD, chart=_chart(sessions, newer), name="The Lees"),
        output_block("budgetary_impact"),
        _card(newer, name="The Lees"),
    ]
    _move(sessions, saved, newer_run_id, content=second)

    earlier = _public_page(sessions, saved, run_id)

    assert _shown(_public_page(sessions, saved)) == second
    # The order and the name are the page's now; the run and the chart are
    # the earlier version's own.
    assert _shown(earlier) == [
        _card(household, output=CHART_CARD, chart=first[2]["chart"], name="The Lees"),
        output_block("budgetary_impact"),
        _card(household, name="The Lees"),
    ]


def test_an_earlier_version_leaves_out_a_household_added_since(sessions) -> None:
    """Nor does it show another variable's chart, or a card taken off the page."""
    saved, run_id, household = _society_report_with_household(sessions)
    _publish(
        sessions,
        saved,
        run_id,
        [
            output_block("budgetary_impact"),
            _card(household),
            _card(household, output=CHART_CARD, chart=_chart(sessions, household)),
        ],
    )
    added = _store_household_run(sessions)
    _link(sessions, saved, added)
    net_income_chart = {
        "variable": "household_net_income",
        "across_earnings": _sides(sessions, household, variable="household_net_income"),
        "at_own_earnings": None,
    }
    second = [
        {"type": "markdown", "markdown": "## Two families"},
        output_block("budgetary_impact"),
        _card(household, output=CHART_CARD, chart=net_income_chart),
        _card(added),
    ]

    _move(sessions, saved, _add_society_run(sessions, saved), content=second)

    assert _shown(_public_page(sessions, saved)) == second
    assert _shown(_public_page(sessions, saved, run_id)) == second[:2]


def test_a_version_stored_before_households_shows_none(sessions) -> None:
    """An entry of ``earlier_runs`` stored without ``cards`` had no household."""
    saved, run_id, household = _society_report_with_household(sessions)
    _publish(sessions, saved, run_id, [output_block("budgetary_impact")])
    _move(sessions, saved, _add_society_run(sessions, saved))
    with sessions.begin() as session:
        page = session.get(PublishedReport, saved.user_report_id)
        assert page is not None
        page.earlier_runs = [
            {
                "run_id": earlier["run_id"],
                "published_at": earlier["published_at"],
            }
            for earlier in page.earlier_runs
        ]
    _edit(sessions, saved, [output_block("budgetary_impact"), _card(household)])

    assert _shown(_public_page(sessions, saved, run_id)) == [
        output_block("budgetary_impact")
    ]


def test_a_published_page_keeps_a_household_taken_off_the_report(sessions) -> None:
    """The page's own household may stay on an edit and on a new version."""
    saved, run_id, household = _society_report_with_household(sessions)
    content = [
        _card(household),
        _card(household, output=CHART_CARD, chart=_chart(sessions, household)),
    ]
    _publish(sessions, saved, run_id, content)
    _take_off(sessions, saved, household)

    unedited = _public_page(sessions, saved)
    with_text = [{"type": "markdown", "markdown": "## A family"}, *content]
    edited = _edit(sessions, saved, with_text)
    moved = _move(sessions, saved, _add_society_run(sessions, saved))
    moved_with_content = _move(
        sessions,
        saved,
        _add_society_run(sessions, saved, days_later=2),
        content=content,
    )

    assert _shown(unedited) == content
    assert _shown(edited) == with_text
    assert _shown(moved) == with_text
    assert _shown(moved_with_content) == content


def test_a_new_household_card_must_be_on_the_report_now(sessions) -> None:
    """A household taken off both the report and the page can't come back."""
    saved, run_id, household = _society_report_with_household(sessions)
    _publish(sessions, saved, run_id, [_card(household)])
    _take_off(sessions, saved, household)
    _edit(sessions, saved, [output_block("budgetary_impact")])
    refusal = f"Household report {household.report_id} isn't on this saved report"

    with pytest.raises(AssociationNotFoundError, match=refusal):
        _edit(sessions, saved, [_card(household)])
    with pytest.raises(AssociationNotFoundError, match=refusal):
        _move(
            sessions,
            saved,
            _add_society_run(sessions, saved),
            content=[_card(household)],
        )
    assert _shown(_public_page(sessions, saved)) == [output_block("budgetary_impact")]


def test_moving_a_page_takes_its_new_content_with_the_run(sessions) -> None:
    saved, run_id, household = _society_report_with_household(sessions)
    _publish(sessions, saved, run_id, [_card(household)])
    newer = _store_household_run(sessions, household.report_id, days_later=1)
    content = [output_block("poverty_impact"), _card(newer)]
    newer_run_id = _add_society_run(sessions, saved)

    moved = _move(sessions, saved, newer_run_id, content=content)

    assert [version.run_id for version in moved.versions] == [newer_run_id, run_id]
    assert _shown(moved) == content
    assert _shown(_public_page(sessions, saved)) == content


def test_moving_a_household_report_without_content_refuses_the_earlier_runs_chart(
    sessions,
) -> None:
    """The kept chart draws the run before, so the newer version can't show it."""
    household = _store_household_run(sessions)
    with sessions.begin() as session:
        saved = store_saved_report(session, report_id=household.report_id)
    first = [output_block(CHART_CARD, chart=_chart(sessions, household))]
    _publish(sessions, saved, household.run_id, first)
    newer = _store_household_run(sessions, household.report_id, days_later=1)

    with pytest.raises(
        AssociationNotFoundError, match=f"Run {newer.run_id} has no calculation"
    ):
        _move(sessions, saved, newer.run_id)
    assert _public_page(sessions, saved).version.run_id == household.run_id

    second = [output_block(CHART_CARD, chart=_chart(sessions, newer))]
    _move(sessions, saved, newer.run_id, content=second)
    assert _shown(_public_page(sessions, saved)) == second
    assert _shown(_public_page(sessions, saved, household.run_id)) == first


def test_a_new_versions_empty_content_takes_every_card_off_the_page(sessions) -> None:
    saved, run_id, household = _society_report_with_household(sessions)
    _publish(sessions, saved, run_id, [_card(household)])

    moved = _move(sessions, saved, _add_society_run(sessions, saved), content=[])

    assert _shown(moved) == []
    assert _shown(_public_page(sessions, saved)) == []


def test_an_edit_of_a_household_report_page_charts_only_its_newest_run(
    sessions,
) -> None:
    """The run before keeps no chart, because it showed none."""
    household = _store_household_run(sessions)
    with sessions.begin() as session:
        saved = store_saved_report(session, report_id=household.report_id)
    without_chart = [output_block(NET_INCOME_CARD)]
    _publish(sessions, saved, household.run_id, without_chart)
    newer = _store_household_run(sessions, household.report_id, days_later=1)
    _move(sessions, saved, newer.run_id)
    of_the_newest = [
        output_block(NET_INCOME_CARD),
        output_block(CHART_CARD, chart=_chart(sessions, newer)),
    ]

    with pytest.raises(
        AssociationNotFoundError, match=f"Run {newer.run_id} has no calculation"
    ):
        _edit(
            sessions,
            saved,
            [output_block(CHART_CARD, chart=_chart(sessions, household))],
        )
    edited = _edit(sessions, saved, of_the_newest)

    assert _shown(edited) == of_the_newest
    assert _shown(_public_page(sessions, saved, household.run_id)) == without_chart


def test_an_edit_changes_only_the_newest_versions_household_runs(sessions) -> None:
    saved, run_id, household = _society_report_with_household(sessions)
    _publish(sessions, saved, run_id, [_card(household)])
    newer_run_id = _add_society_run(sessions, saved)
    _move(sessions, saved, newer_run_id)
    newer = _store_household_run(sessions, household.report_id, days_later=1)

    edited = _edit(sessions, saved, [_card(newer)])

    assert [version.run_id for version in edited.versions] == [newer_run_id, run_id]
    assert _shown(_public_page(sessions, saved)) == [_card(newer)]
    assert _shown(_public_page(sessions, saved, run_id)) == [_card(household)]


def test_a_card_without_a_household_is_stored_without_the_new_fields(sessions) -> None:
    """The release before this one, which refuses unknown fields, can read it."""
    saved, run_id, household = _society_report_with_household(sessions)
    budget = {"type": "output", "output": "budgetary_impact", "width": "full"}
    captioned = {**budget, "output": "poverty_impact", "caption": "In 2026."}

    _publish(sessions, saved, run_id, [output_block("budgetary_impact")])
    assert _stored_rows(sessions, saved) == [budget]

    _edit(sessions, saved, [output_block("poverty_impact", caption="In 2026.")])
    assert _stored_rows(sessions, saved) == [captioned]

    _move(
        sessions,
        saved,
        _add_society_run(sessions, saved),
        content=[output_block("budgetary_impact"), _card(household)],
    )
    assert _stored_rows(sessions, saved) == [
        budget,
        {
            **budget,
            "output": NET_INCOME_CARD,
            "household": {
                "report_id": str(household.report_id),
                "run_id": str(household.run_id),
                "name": "Married couple, two children",
            },
        },
    ]
