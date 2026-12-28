from policyengine_api import constants
from policyengine_api.constants import get_report_output_cache_version
from policyengine_api.data.v1_models import ReportOutput
from policyengine_api.services.economic_impact_request import EconomicImpactRequest


class FinishedImpacts:
    """Stand in for the economy service: every request has the same result."""

    def __init__(self, result: dict | None = None) -> None:
        """Keep the result to answer with; None means nothing is finished."""
        self.result = result

    def find_finished_economic_impact(
        self, _impact_request: EconomicImpactRequest, _time_period: str
    ) -> dict | None:
        """Return the result, whatever is requested."""
        return self.result


def insert_outdated_report_output(
    orm_session_factory, monkeypatch, country_id: str, **fields
) -> int:
    """Save a report output under the previous report-output cache version.

    The cache version is computed with the ``report_output`` schema version set
    to 3, and the schema version is set back to 4 before the record is saved,
    so the record reads as outdated against the current cache version.
    ``fields`` are the record's other columns, e.g. its simulation IDs, year
    and output; its status is "complete" unless given.
    """
    monkeypatch.setitem(constants.RUNTIME_CACHE_SCHEMA_VERSIONS, "report_output", 3)
    outdated_cache_version = get_report_output_cache_version(country_id)
    monkeypatch.setitem(constants.RUNTIME_CACHE_SCHEMA_VERSIONS, "report_output", 4)
    assert outdated_cache_version != get_report_output_cache_version(country_id)
    with orm_session_factory.begin() as session:
        outdated = ReportOutput(
            country_id=country_id,
            api_version=outdated_cache_version,
            **{"status": "complete", **fields},
        )
        session.add(outdated)
        session.flush()
        return outdated.id
