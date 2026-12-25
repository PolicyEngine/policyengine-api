"""The API's own finished economy result for an API v1 report."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from policyengine_api.data.uk_regions import normalise_uk_region
from policyengine_api.services.economic_impact_request import EconomicImpactRequest
from policyengine_api.utils.get_current_law import get_current_law_policy_id

if TYPE_CHECKING:
    from collections.abc import Iterator

    from policyengine_api.data.v1_models import ReportOutput, Simulation

# Region codes that saved simulations can hold and the economy routes refuse, in
# their usual spelling, each with the code that clients request instead.
REPLACED_REGION_CODES = {("uk", "country/ni"): "country/northern_ireland"}


class EconomyResultNotReadyError(Exception):
    """Raised when a report is marked complete before the API has its result."""

    def __init__(self) -> None:
        """Say what the client can do."""
        super().__init__(
            "The API has no finished calculation for this report. Request it from "
            "the economy endpoint, with only region and time_period, and send this "
            "update again once its status is ok."
        )


class FinishedEconomicImpacts(Protocol):
    """Where a report's result comes from: finished economic impacts, by request."""

    def find_finished_economic_impact(
        self, impact_request: EconomicImpactRequest, time_period: str
    ) -> dict | None:
        """Return the finished impact this request names, or None."""


def _usual_region_code(country_id: str, region: str) -> str:
    """Return the region with its type and code in their usual case.

    A UK constituency or local authority can be stored by name or by code, so it
    is only normalised as the simulation service does.
    """
    if country_id != "us":
        return normalise_uk_region(region)
    region_type, slash, value = region.strip().partition("/")
    region_type = region_type.lower()
    if not slash or region_type == "state":
        return f"{region_type}{slash}{value.lower()}"
    return f"{region_type}/{value.upper()}"


def _region_spellings(country_id: str, regions: list[str]) -> list[str]:
    """Return each way a client may have requested the calculation's region.

    A simulation can be stored under one spelling and requested under another,
    and the economy cache tells them apart. The stored spellings come first,
    since a report's own page requests those.
    """
    spellings = [*regions, _usual_region_code(country_id, regions[0])]
    replaced = [
        REPLACED_REGION_CODES.get(
            (country_id, _usual_region_code(country_id, region)), region
        )
        for region in spellings
    ]
    return list(dict.fromkeys(replaced))


def economic_impact_requests(
    report_output: ReportOutput, baseline: Simulation, reform: Simulation | None
) -> Iterator[EconomicImpactRequest]:
    """Yield the requests that name this report's calculation, likeliest first.

    They differ only in how the region is spelt. A report on one simulation
    compares its policy with itself, and a policy ID of 0 means current law, as
    on the economy route. Raise ValueError when the simulations are on
    different places.
    """
    reform = reform or baseline
    regions = [baseline.population_id, reform.population_id]
    if regions[0].casefold() != regions[1].casefold():
        msg = "An economy report's simulations must be on the same place"
        raise ValueError(msg)
    country_id = report_output.country_id
    for region in _region_spellings(country_id, regions):
        yield EconomicImpactRequest(
            country_id=country_id,
            policy_id=reform.policy_id or get_current_law_policy_id(country_id),
            baseline_policy_id=(
                baseline.policy_id or get_current_law_policy_id(country_id)
            ),
            region=region,
            dataset="default",
            options={},
            api_version=None,
        )
