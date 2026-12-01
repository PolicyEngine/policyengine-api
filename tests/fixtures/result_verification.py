"""Synthetic evidence for tests that exercise guards independently of computation."""

from policyengine_api.constants import (
    COUNTRY_PACKAGE_VERSIONS,
    get_report_output_cache_version,
)
from policyengine_api.runtime_cache.result_verification import result_digest


def result_evidence(output, *, model_version=None, report_cache_version=None):
    """Build a trusted stored marker for already-computed test output."""
    digest = result_digest(output)
    assert digest is not None
    return {
        "digest": digest,
        "model_version": model_version or COUNTRY_PACKAGE_VERSIONS["us"],
        "report_cache_version": report_cache_version
        or get_report_output_cache_version("us"),
    }


def verify_stored_result(factory, model, record_id):
    """Seed evidence for a completion to isolate the subsequent route checks."""
    with factory.begin() as session:
        row = session.get(model, record_id)
        assert row.status == "complete"
        assert row.output is not None
        row.output_verification = result_evidence(row.output)
