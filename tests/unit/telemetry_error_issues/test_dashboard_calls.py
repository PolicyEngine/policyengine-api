"""Tests for reporting dashboard calls that API v1 refuses with a 4xx status."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import unquote

import pytest
from google.cloud import bigquery
from telemetry_error_issues.bigquery import BigQueryClient, fetch_dashboard_calls
from telemetry_error_issues.dashboard_calls import (
    DashboardCalls,
    RefusedCallGroup,
    build_refused_call_groups,
)
from telemetry_error_issues.rendering import (
    issue_body,
    issue_section,
    issue_title,
    parse_state,
)
from telemetry_error_issues.window import reporting_window

from tests.unit.telemetry_error_issues.bigquery_support import (
    ACCESS_TOKEN,
    FakeBigQueryClient,
    sent_parameters,
)
from tests.unit.telemetry_error_issues.github_support import (
    FakeGitHub,
    bot_issue,
    failures,
    groups_for_report_date,
    sync,
)
from tests.unit.telemetry_error_issues.report_support import (
    FINGERPRINT_KEY,
    LOG_SOURCE,
    REPORT_DATE,
    WINDOW_NOON,
    input_orders,
)

HOUSEHOLD_ROUTE = "/v2/household-calculations"
POLICY_ROUTE = "/<country_id>/policy"
SOUTH_CAROLINA = "south-carolina-2026-tax-changes"
KEEP_YOUR_PAY = "keep-your-pay-act"


def _calls(
    calls: int, *, status_code: int = 422, days_ago: int = 0, **overrides: object
) -> DashboardCalls:
    """Return calls in the hour after noon Eastern, ``days_ago`` from the window."""
    hour = WINDOW_NOON - timedelta(days=days_ago)
    fields: dict[str, object] = {
        "service_name": "policyengine-api",
        "environment_name": "production",
        "route": HOUSEHOLD_ROUTE,
        "dashboard": SOUTH_CAROLINA,
        "status_code": status_code,
        "hour": hour,
        "calls": calls,
        "first_call": hour + timedelta(minutes=5),
        "last_call": hour + timedelta(minutes=50),
    }
    fields.update(overrides)
    return DashboardCalls(**fields)


def _groups(calls: list[DashboardCalls]) -> list[RefusedCallGroup]:
    return build_refused_call_groups(
        calls, reporting_window(REPORT_DATE), FINGERPRINT_KEY
    )


def _only_group(calls: list[DashboardCalls]) -> RefusedCallGroup:
    (group,) = _groups(calls)
    return group


@pytest.mark.parametrize(
    ("calls", "expected_actions"),
    [
        ([_calls(5)], ["created"]),
        ([_calls(3), _calls(2, dashboard=KEEP_YOUR_PAY)], ["created"]),
        ([_calls(5), _calls(40, status_code=202)], ["created"]),
        ([_calls(4)], ["below-threshold"]),
        ([_calls(4), _calls(9, days_ago=1)], ["below-threshold"]),
        (
            [_calls(3), _calls(2, status_code=400)],
            ["below-threshold", "below-threshold"],
        ),
        (
            [_calls(3), _calls(2, route=POLICY_ROUTE)],
            ["below-threshold", "below-threshold"],
        ),
    ],
    ids=[
        "five-from-one-dashboard",
        "five-from-two-dashboards",
        "five-among-many-successes",
        "four",
        "four-and-more-the-day-before",
        "five-with-two-statuses",
        "five-on-two-routes",
    ],
)
def test_sync_opens_an_issue_at_five_refused_calls_on_the_reported_day(
    calls: list[DashboardCalls], expected_actions: list[str]
) -> None:
    github = FakeGitHub()

    result = sync(_groups(calls), github)

    assert [action.action for action in result.actions] == expected_actions
    assert len(github.issues) == expected_actions.count("created")


@pytest.mark.parametrize(
    "calls",
    [
        [_calls(9, status_code=202)],
        [_calls(9, status_code=500)],
        [_calls(9, days_ago=1)],
        [_calls(9, environment_name="staging")],
        [_calls(9, dashboard=None)],
        [_calls(9, dashboard="SENTINEL page?income=1")],
    ],
    ids=[
        "successes",
        "server-errors",
        "the-day-before",
        "staging",
        "no-dashboard-name",
        "not-a-dashboard-name",
    ],
)
def test_calls_that_are_not_refused_named_production_calls_of_the_day_are_ignored(
    calls: list[DashboardCalls],
) -> None:
    assert _groups(calls) == []


def test_each_route_and_status_has_a_group_listing_its_dashboards() -> None:
    groups = _groups(
        [
            _calls(4),
            _calls(9, dashboard=KEEP_YOUR_PAY),
            _calls(1, dashboard=KEEP_YOUR_PAY, status_code=400),
            _calls(3, dashboard="watca", route=POLICY_ROUTE),
        ]
    )

    assert [
        (
            group.route,
            group.status_code,
            [
                (refusals.dashboard, refusals.refused_calls, refusals.calls)
                for refusals in group.dashboards
            ],
        )
        for group in groups
    ] == [
        (HOUSEHOLD_ROUTE, 422, [(KEEP_YOUR_PAY, 9, 10), (SOUTH_CAROLINA, 4, 4)]),
        (POLICY_ROUTE, 422, [("watca", 3, 3)]),
        (HOUSEHOLD_ROUTE, 400, [(KEEP_YOUR_PAY, 1, 10)]),
    ]
    assert len({group.fingerprint for group in groups}) == 3


def test_a_group_keeps_its_fingerprint_when_its_dashboards_change() -> None:
    first = _only_group([_calls(5)])
    later = _only_group([_calls(8, dashboard=KEEP_YOUR_PAY)])

    assert first.fingerprint == later.fingerprint


def test_groups_are_the_same_in_any_input_order() -> None:
    calls = [
        _calls(3),
        _calls(3, dashboard=KEEP_YOUR_PAY),
        _calls(2, dashboard="watca", status_code=400),
        _calls(2, dashboard="watca", status_code=422),
        _calls(3, route=POLICY_ROUTE),
    ]
    by_order = {order: _groups(items) for order, items in input_orders(calls).items()}

    assert len(by_order["forward"]) == 3
    assert by_order["reversed"] == by_order["forward"]
    assert by_order["shuffled"] == by_order["forward"]


def test_the_issue_names_the_route_status_and_each_dashboards_counts() -> None:
    group = _only_group(
        [
            _calls(1200),
            _calls(9, days_ago=2),
            _calls(1, dashboard=KEEP_YOUR_PAY, status_code=202),
            _calls(3, dashboard=KEEP_YOUR_PAY),
        ]
    )
    window = reporting_window(REPORT_DATE)

    title = issue_title(group)
    body = issue_body(group, window, LOG_SOURCE)

    assert title == (
        "[telemetry] policyengine-api: HTTP 422 for dashboards on "
        f"`{HOUSEHOLD_ROUTE}` ({group.fingerprint})"
    )
    assert (
        f"| `{SOUTH_CAROLINA}` | 1,200 | 1,200 | 100% "
        "| 2026-10-20 12:05 EDT | 2026-10-20 12:50 EDT |"
    ) in body
    assert (
        f"| `{KEEP_YOUR_PAY}` | 3 | 4 | 75% "
        "| 2026-10-20 12:05 EDT | 2026-10-20 12:50 EDT |"
    ) in body
    assert "- Window: 2026-10-20 00:00 EDT to 2026-10-21 00:00 EDT" in body
    assert parse_state(body) == {
        "algorithm": 2,
        "fingerprint": group.fingerprint,
        "kind": "refused_dashboard_calls",
        "window_end": "2026-10-21T04:00:00+00:00",
    }


def test_the_issues_logs_link_selects_the_refused_calls_of_the_day() -> None:
    group = _only_group([_calls(5)])

    section = unquote(issue_section(group, reporting_window(REPORT_DATE), LOG_SOURCE))

    for clause in (
        'jsonPayload."event.name"="request.completed"',
        'jsonPayload."service.name"="policyengine-api"',
        'jsonPayload."deployment.environment.name"="production"',
        f'jsonPayload."http.route"="{HOUSEHOLD_ROUTE}"',
        'jsonPayload."http.response.status_code"=422',
        'jsonPayload.attributes."caller.dashboard":*',
        'timestamp>="2026-10-20T04:00:00Z"',
        'timestamp<"2026-10-21T04:00:00Z"',
    ):
        assert clause in section


def test_sync_opens_refused_call_issues_before_error_group_issues() -> None:
    refused = _groups([_calls(3), _calls(3, dashboard=KEEP_YOUR_PAY)])
    github = FakeGitHub()

    result = sync([*refused, *groups_for_report_date(failures(3))], github)

    assert github.issues[1]["title"] == issue_title(refused[0])
    assert [(action.kind, action.action) for action in result.actions] == [
        ("refused_dashboard_calls", "created"),
        ("exception", "created"),
    ]
    assert result.actions[0].production_occurrences == 6
    assert github.issues[1]["labels"] == [
        {"name": "telemetry-error"},
        {"name": "service: policyengine-api"},
    ]


@pytest.mark.parametrize(
    ("closed_at", "refused_calls", "expected_action", "expected_state"),
    [
        ("2026-10-18T12:00:00Z", 5, "reopened", "open"),
        ("2026-10-18T12:00:00Z", 4, "updated", "closed"),
        # The refused calls came within 24 hours of closing.
        ("2026-10-20T12:00:00Z", 5, "updated", "closed"),
    ],
)
def test_sync_reopens_a_closed_issue_at_five_refused_calls_a_day_after_closing(
    closed_at: str, refused_calls: int, expected_action: str, expected_state: str
) -> None:
    group = _only_group([_calls(refused_calls)])
    earlier = reporting_window(REPORT_DATE - timedelta(days=1))
    github = FakeGitHub(
        [
            bot_issue(
                7,
                title=issue_title(group),
                body=issue_body(group, earlier, LOG_SOURCE),
                state="closed",
                state_reason="completed",
                closed_at=closed_at,
            )
        ]
    )

    result = sync([group], github)

    assert [action.action for action in result.actions] == [expected_action]
    assert github.issues[7]["state"] == expected_state


def test_the_query_counts_named_dashboards_completed_requests_by_hour() -> None:
    hour = datetime(2026, 10, 20, 16, 0, tzinfo=UTC)
    fake = FakeBigQueryClient(
        {
            "dashboard-calls": [
                {
                    "service_name": "policyengine-api",
                    "environment_name": "production",
                    "route": HOUSEHOLD_ROUTE,
                    "dashboard": SOUTH_CAROLINA,
                    "status_code": "422",
                    "hour": hour,
                    "calls": 4,
                    "first_call": hour + timedelta(minutes=5),
                    "last_call": hour + timedelta(minutes=50),
                }
            ]
        }
    )
    client = BigQueryClient(LOG_SOURCE, ACCESS_TOKEN, fake.factory)

    calls = fetch_dashboard_calls(client, reporting_window(REPORT_DATE))

    assert calls == [_calls(4)]
    ((sql, _job_config),) = fake.queries
    assert "FROM `_AllLogs`" in sql
    assert """'$.attributes."caller.dashboard"'""" in sql
    parameters = sent_parameters(fake)
    assert parameters["window_start"] == bigquery.ScalarQueryParameter(
        "window_start", "TIMESTAMP", datetime(2026, 10, 20, 4, 0, tzinfo=UTC)
    )
    assert parameters["window_end"] == bigquery.ScalarQueryParameter(
        "window_end", "TIMESTAMP", datetime(2026, 10, 21, 4, 0, tzinfo=UTC)
    )
