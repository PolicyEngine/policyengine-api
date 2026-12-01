"""Synthetic evidence for tests that exercise guards independently of computation."""

from dataclasses import asdict, replace

from policyengine_api.runtime_cache.result_verification import (
    CalculationRuntime,
    result_digest,
)


def result_evidence(
    output, *, model_version=None, core_version=None, report_cache_version=None
):
    """Build a trusted stored marker for already-computed test output."""
    digest = result_digest(output)
    assert digest is not None
    runtime = CalculationRuntime.installed("us")
    runtime = replace(
        runtime,
        model_version=model_version or runtime.model_version,
        core_version=core_version or runtime.core_version,
        report_cache_version=report_cache_version or runtime.report_cache_version,
    )
    return {"digest": digest, **asdict(runtime)}


def verify_stored_result(factory, model, record_id):
    """Seed evidence for a completion to isolate the subsequent route checks."""
    with factory.begin() as session:
        row = session.get(model, record_id)
        assert row.status == "complete"
        assert row.output is not None
        row.output_verification = result_evidence(row.output)
