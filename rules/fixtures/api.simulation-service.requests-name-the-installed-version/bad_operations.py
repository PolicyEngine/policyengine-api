"""Sends an API v2 report request that names no version.

API v1 sent every API v2 request this way until 2026-12, so the simulation
service ran each one on its newest .py version, which can be ahead of API v1's.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import httpx


def post_report(http_client: httpx.Client, body: dict[str, Any]) -> httpx.Response:
    """Send the body as its caller built it."""
    return http_client.post("/reports", json=body)
