"""Find dashboards whose calls API v1 mostly refuses, by route and status.

A refused call is one answered with a 4xx status. It is logged below ERROR
and one is usually the caller's mistake, so the error groups leave it out.
But a dashboard that gets one for most of its calls is broken for everyone who
opens it. The website names the dashboard each call is for, and API v1 records
the name as ``caller.dashboard``; calls without a name are never counted.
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
# A dashboard is reported when, on one route, at least this many of its calls
# were refused in the seven days up to the end of the window, one or more of
# them in the window, and at least this share of its calls in those days.
MIN_REFUSED_CALLS = 3
MIN_REFUSED_SHARE = 0.5
LOWEST_REFUSED_STATUS = 400
HIGHEST_REFUSED_STATUS = 499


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
    """One dashboard's calls to one route in the seven days.

    ``refused`` holds the calls that were refused. Without any, the dashboard
    doesn't meet the thresholds, and has no status or refusal times.
    """

    dashboard: str
    calls: int
    refused_in_window: int
    refused: tuple[DashboardCalls, ...]

    @property
    def refused_calls(self) -> int:
        """Return how many calls were refused, whatever 4xx status they got."""
        return sum(item.calls for item in self.refused)

    @property
    def refused_share(self) -> float:
        """Return the share of the dashboard's calls that were refused."""
        return self.refused_calls / self.calls

    @property
    def first_refused(self) -> datetime:
        """Return when the first of the refused calls completed."""
        return min(item.first_call for item in self.refused)

    @property
    def last_refused(self) -> datetime:
        """Return when the last of the refused calls completed."""
        return max(item.last_call for item in self.refused)

    @property
    def status_code(self) -> int | None:
        """Return the status most of the refused calls got, the lowest if tied."""
        totals: Counter[int] = Counter()
        for item in self.refused:
            if item.status_code is not None:
                totals[item.status_code] += item.calls
        status_code, _ = min(totals.items(), key=lambda total: (-total[1], total[0]))
        return public_status(status_code)

    @property
    def meets_thresholds(self) -> bool:
        """Return whether the dashboard is reported."""
        return (
            self.refused_in_window > 0
            and self.refused_calls >= MIN_REFUSED_CALLS
            and self.refused_share >= MIN_REFUSED_SHARE
        )


@dataclass(frozen=True)
class RefusedCallGroup:
    """Dashboards whose calls to one route mostly get the same 4xx status."""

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
        """Return the listed dashboards' refused calls in the window."""
        return sum(refusals.refused_in_window for refusals in self.dashboards)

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


def _refusals(
    dashboard: str, calls: list[DashboardCalls], window: ReportingWindow
) -> DashboardRefusals:
    refused = [item for item in calls if item.refused]
    return DashboardRefusals(
        dashboard=dashboard,
        calls=sum(item.calls for item in calls),
        refused_in_window=sum(
            item.calls for item in refused if item.hour >= window.start
        ),
        refused=tuple(sorted(refused, key=lambda item: (item.hour, item.status_code))),
    )


def build_refused_call_groups(
    dashboard_calls: Iterable[DashboardCalls], window: ReportingWindow, key: bytes
) -> list[RefusedCallGroup]:
    """Return the reported dashboards, grouped by service, route and status.

    A dashboard whose calls to a route got several 4xx statuses is in the
    group of the one most of them got. Groups and the dashboards in them are
    ordered by refused calls, most first.
    """
    calls_by_dashboard: dict[tuple[str, str, str], list[DashboardCalls]] = {}
    for item in dashboard_calls:
        if (
            environment_class(item.environment_name) == "production"
            and window.week_start <= item.hour < window.end
            and is_dashboard_name(item.dashboard)
        ):
            place = (
                service_family(item.service_name),
                public_route(item.route),
                str(item.dashboard),
            )
            calls_by_dashboard.setdefault(place, []).append(item)
    members: dict[tuple[str, str, int | None], list[DashboardRefusals]] = {}
    for (family, route, dashboard), calls in calls_by_dashboard.items():
        refusals = _refusals(dashboard, calls, window)
        if refusals.meets_thresholds:
            members.setdefault((family, route, refusals.status_code), []).append(
                refusals
            )
    groups = [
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
                    key=lambda refusals: (-refusals.refused_calls, refusals.dashboard),
                )
            ),
        )
        for (family, route, status_code), dashboards in members.items()
    ]
    return sorted(
        groups,
        key=lambda group: (
            -sum(refusals.refused_calls for refusals in group.dashboards),
            group.fingerprint,
        ),
    )
