"""The PolicyEngine app's address, which links API v1 sends point into.

``POLICYENGINE_APP_URL`` names it, such as ``https://app.policyengine.org``:
an ``https`` address (``http`` only for a local app), with no query or
fragment, for the links' paths to follow. Invitation and type-change emails
link to it (:mod:`policyengine_api.libs.postmark_email`), and so do the
links the MCP server's tools answer
(:mod:`policyengine_api.fastapi_routes.v2.mcp`). Error messages never repeat
the setting's value.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from collections.abc import Mapping

POLICYENGINE_APP_URL_ENV = "POLICYENGINE_APP_URL"
LOCAL_APP_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class AppUrlConfigurationError(RuntimeError):
    """Raised when ``POLICYENGINE_APP_URL`` is not a usable address."""


def checked_app_url(value: str) -> str:
    """Return the app's address without a trailing slash, or raise."""
    parts = urlsplit(value)
    local = parts.scheme == "http" and parts.hostname in LOCAL_APP_HOSTS
    if not parts.netloc or not (parts.scheme == "https" or local):
        msg = (
            f"{POLICYENGINE_APP_URL_ENV} must be an https address (http only "
            "for localhost)"
        )
        raise AppUrlConfigurationError(msg)
    if parts.query or parts.fragment or value.endswith(("?", "#")):
        msg = f"{POLICYENGINE_APP_URL_ENV} must have no query or fragment"
        raise AppUrlConfigurationError(msg)
    return value.rstrip("/")


def load_app_url(environ: Mapping[str, str] | None = None) -> str | None:
    """Return the app's address without a trailing slash, or None when unset."""
    values = os.environ if environ is None else environ
    value = values.get(POLICYENGINE_APP_URL_ENV, "").strip()
    if not value:
        return None
    return checked_app_url(value)
