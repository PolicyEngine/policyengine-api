"""The versions API v1 adds to each API v2 request to the simulation service."""

from __future__ import annotations

from policyengine_api.constants import COUNTRY_PACKAGE_VERSIONS, POLICYENGINE_VERSION


def installed_versions(country_id: str) -> dict[str, str]:
    """Return the fields naming API v1's .py version and the country's package."""
    return {
        "policyengine_version": POLICYENGINE_VERSION,
        "country_package_version": COUNTRY_PACKAGE_VERSIONS[country_id],
    }
