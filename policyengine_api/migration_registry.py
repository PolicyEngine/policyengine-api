"""Typed migration registry for route-group metadata."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RouteGroupConfig:
    """A migratable route group and the URL path segments that identify its requests.

    ``db_entity`` and ``sim_flow`` select which database-source and
    simulation-compute flags apply to the group's requests.
    """

    name: str
    path_segments: tuple[str, ...]
    db_entity: str | None = None
    sim_flow: str | None = None


# Path segments of removed routes (the liveness and readiness checks, the v1
# saved-policy, user-profile and policy search routes) stay listed, so
# requests that still arrive for them are labelled in the request logs.
ROUTE_GROUPS: tuple[RouteGroupConfig, ...] = (
    RouteGroupConfig(
        name="health",
        path_segments=(
            "health",
            "simulation-gateway-check",
            "liveness-check",
            "readiness-check",
            "deployment",
        ),
    ),
    RouteGroupConfig(
        name="specification",
        path_segments=("specification",),
    ),
    RouteGroupConfig(
        name="metadata",
        path_segments=(
            "metadata",
            "countries",
            "datasets",
            "dynamic-parameter-values",
            "dynamic-parameters",
            "economy-options",
            "model-catalog",
            "parameter-values",
            "parameters",
            "regions",
            "tax-benefit-model-versions",
            "tax-benefit-models",
            "variables",
        ),
        db_entity="metadata",
    ),
    RouteGroupConfig(
        name="policy",
        path_segments=(
            "policy",
            "policies",
            "dynamics",
            "user-policy",
            "user-policies",
            "user-dynamics",
        ),
        db_entity="policy",
    ),
    RouteGroupConfig(
        name="household",
        path_segments=(
            "household",
            "households",
            "household-calculations",
            "user-household",
            "user-households",
            "calculate",
            "calculate-full",
        ),
        db_entity="household",
        sim_flow="household",
    ),
    RouteGroupConfig(
        name="economy",
        path_segments=("economy",),
        db_entity="simulation",
        sim_flow="economy",
    ),
    RouteGroupConfig(
        name="simulation",
        path_segments=("simulation", "simulations", "user-simulations"),
        db_entity="simulation",
        sim_flow="economy",
    ),
    RouteGroupConfig(
        name="report",
        path_segments=(
            "report",
            "reports",
            "household-run-calculations",
            "user-reports",
            "shared-reports",
            "team-reports",
            "published-reports",
        ),
        db_entity="report",
        sim_flow="report",
    ),
    RouteGroupConfig(
        name="user_profile",
        path_segments=("user-profile", "me", "admin"),
        db_entity="user",
    ),
)

ROUTE_GROUP_BY_SEGMENT = {
    segment: group.name for group in ROUTE_GROUPS for segment in group.path_segments
}

ROUTE_GROUP_CONFIG_BY_NAME = {group.name: group for group in ROUTE_GROUPS}
