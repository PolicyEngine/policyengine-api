"""Sends an API v2 report request that names API v1's installed versions."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from policyengine_api.libs.simulation_service_operations import with_installed_versions

if TYPE_CHECKING:
    import httpx


def post_report(http_client: httpx.Client, body: dict[str, Any]) -> httpx.Response:
    """Send the body naming the .py version API v1 is deployed with."""
    return http_client.post(
        "/reports", json=with_installed_versions(body, body["country"])
    )
