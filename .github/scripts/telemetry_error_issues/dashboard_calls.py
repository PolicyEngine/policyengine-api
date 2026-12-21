"""Find dashboard calls that API v1 refuses, grouped by route and status.

A refused call is one answered with a 4xx status. It is logged below ERROR,
so the error groups leave it out. The website names the dashboard each call
is for, and API v1 records the name as ``caller.dashboard``; calls without a
name are never counted.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

from telemetry_error_issues.normalization import (
    environment_class,
    is_dashboard_name,
    public_family,
    public_route,
    public_status,
    service_family,
)
from telemetry_error_issues.records import keyed_fingerprint

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

    from telemetry_error_issues.window import ReportingWindow

REFUSED_CALLS_KIND = "refused_dashboard_calls"
# A group opens an issue when dashboards' calls to its route got its status at
# least this many times in the window. A closed issue reopens when they did at
# least this many times from 24 hours after it was closed.
MIN_REFUSED_CALLS = 5
LOWEST_REFUSED_STATUS = 400
HIGHEST_REFUSED_STATUS = 499


def enough_refused_calls(refused_calls: int) -> bool:
    """Return whether this many refused calls open or reopen an issue."""
    return refused_calls >= MIN_REFUSED_CALLS


class DashboardCalls(NamedTuple):
    """One dashboard's calls to one route that got one status in one hour."""

    service_name: str
    environment_name: str | None
    route: str | None
    dashboard: str | None
    status_code: int | None
    hour: datetime
    calls: int
    first_call: datetime
    last_call: datetime

    @property
    def refused(self) -> bool:
        """Return whether API v1 refused the calls."""
        return (
            self.status_code is not None
            and LOWEST_REFUSED_STATUS <= self.status_code <= HIGHEST_REFUSED_STATUS
        )


@dataclass(frozen=True)
class DashboardRefusals:
    """One dashboard's calls to one route in the window that got one 4xx status.

    ``calls`` counts all of the dashboard's calls to the route in the window,
    whatever their status. ``refused`` holds at least one item.
    """

    dashboard: str
    calls: int
    refused: tuple[DashboardCalls, ...]

    @property
    def refused_calls(self) -> int:
        """Return how many of the dashboard's calls got the status."""
        return sum(item.calls for item in self.refused)

    @property
    def refused_share(self) -> float:
        """Return the share of the dashboard's calls that got the status."""
        return self.refused_calls / self.calls

    @property
    def first_refused(self) -> datetime:
        """Return when the first of the refused calls completed."""
        return min(item.first_call for item in self.refused)

    @property
    def last_refused(self) -> datetime:
        """Return when the last of the refused calls completed."""
        return max(item.last_call for item in self.refused)


@dataclass(frozen=True)
class RefusedCallGroup:
    """Dashboards' calls to one route that got the same 4xx status in the window."""

    fingerprint: str
    family: str
    route: str
    status_code: int | None
    dashboards: tuple[DashboardRefusals, ...]
    kind: str = REFUSED_CALLS_KIND
    # Only production calls are counted.
    staging_occurrences: int = 0

    @property
    def production_occurrences(self) -> int:
        """Return the refused calls in the window."""
        return sum(refusals.refused_calls for refusals in self.dashboards)

    def production_since(self, moment: datetime) -> tuple[int, int]:
        """Return refused calls in the whole hours from ``moment``, as two counts.

        They are the occurrences and the affected requests, which for refused
        calls are the same.
        """
        refused_calls = sum(
            item.calls
            for refusals in self.dashboards
            for item in refusals.refused
            if item.hour >= moment
        )
        return refused_calls, refused_calls


def _call_order(item: DashboardCalls) -> tuple[object, ...]:
    return (
        item.hour,
        item.first_call,
        item.last_call,
        item.calls,
        item.service_name,
        item.environment_name or "",
    )


def build_refused_call_groups(
    dashboard_calls: Iterable[DashboardCalls], window: ReportingWindow, key: bytes
) -> list[RefusedCallGroup]:
    """Return a group for each service, route and 4xx status refused in the window.

    Each lists the dashboards whose calls got that status, most refused calls
    first. Groups with the most refused calls come first. Whether a group
    opens an issue is decided when the issues are synced.
    """
    counted = [
        item
        for item in dashboard_calls
        if environment_class(item.environment_name) == "production"
        and window.start <= item.hour < window.end
        and is_dashboard_name(item.dashboard)
    ]
    all_calls: Counter[tuple[str, str, str]] = Counter()
    refused: dict[tuple[str, str, int | None], dict[str, list[DashboardCalls]]] = {}
    for item in counted:
        family = service_family(item.service_name)
        route = public_route(item.route)
        dashboard = str(item.dashboard)
        all_calls[family, route, dashboard] += item.calls
        if item.refused:
            place = (family, route, public_status(item.status_code))
            refused.setdefault(place, {}).setdefault(dashboard, []).append(item)
    groups = []
    for (family, route, status_code), by_dashboard in refused.items():
        dashboards = [
            DashboardRefusals(
                dashboard=dashboard,
                calls=all_calls[family, route, dashboard],
                refused=tuple(sorted(items, key=_call_order)),
            )
            for dashboard, items in by_dashboard.items()
        ]
        groups.append(
            RefusedCallGroup(
                fingerprint=keyed_fingerprint(
                    (REFUSED_CALLS_KIND, family, route, str(status_code)), key
                ),
                family=public_family(family),
                route=route,
                status_code=status_code,
                dashboards=tuple(
                    sorted(
                        dashboards,
                        key=lambda refusals: (
                            -refusals.refused_calls,
                            refusals.dashboard,
                        ),
                    )
                ),
            )
        )
    return sorted(
        groups, key=lambda group: (-group.production_occurrences, group.fingerprint)
    )
