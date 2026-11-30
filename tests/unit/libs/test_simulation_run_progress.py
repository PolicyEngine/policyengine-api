"""Unit tests for reading a running job's stage fields and runtime estimates.

``SimulationRunProgress.from_status`` reads the optional fields the
Simulation Entrypoint adds to ``GET /jobs/{job_id}`` for a running job. The
tests of how ``SimulationAPIModal`` polls a job are in
``test_simulation_entrypoint.py``.
"""

import pytest

from policyengine_api.libs.simulation_entrypoint import SimulationRunProgress
from tests.fixtures.libs.simulation_entrypoint import MOCK_RUNTIME_ESTIMATE_FIELDS


class TestSimulationRunProgress:
    def test__given_unknown_stage__then_keeps_it(self):
        run_progress = SimulationRunProgress.from_status(
            {"status": "running", "stage": "a_future_stage", "progress": 40}
        )

        assert run_progress.to_dict() == {
            "stage": "a_future_stage",
            "progress": 40,
        }

    def test__given_elapsed_times_without_an_estimate__then_reads_them(self):
        # A job on the default progress plan has no expected durations; the
        # elapsed times come on every running poll with stage reporting.
        run_progress = SimulationRunProgress.from_status(
            {
                "status": "running",
                "stage": "queued",
                "progress": 0,
                "progress_max": 1,
                "elapsed_seconds": 3.5,
                "stage_elapsed_seconds": 3.5,
            }
        )

        assert run_progress.to_dict() == {
            "stage": "queued",
            "progress": 0,
            "progress_max": 1,
            "elapsed_seconds": 3.5,
            "stage_elapsed_seconds": 3.5,
        }

    @pytest.mark.parametrize(
        ("invalid_field", "invalid_value"),
        [
            ("expected_duration_seconds", -1.0),
            ("expected_duration_p90_seconds", float("inf")),
            ("stage_expected_seconds", "four minutes"),
            ("elapsed_seconds", float("nan")),
            ("stage_elapsed_seconds", {"seconds": 3}),
            ("estimate_sample_count", 0),
            ("estimate_sample_count", 12.5),
        ],
    )
    def test__given_one_invalid_estimate_field__then_leaves_out_only_that_field(
        self, invalid_field, invalid_value
    ):
        run_progress = SimulationRunProgress.from_status(
            {
                "status": "running",
                "stage": "simulating",
                "progress": 41,
                "progress_max": 88,
                **MOCK_RUNTIME_ESTIMATE_FIELDS,
                invalid_field: invalid_value,
            }
        )

        valid_estimate_fields = {
            field_name: value
            for field_name, value in MOCK_RUNTIME_ESTIMATE_FIELDS.items()
            if field_name != invalid_field
        }
        assert run_progress.to_dict() == {
            "stage": "simulating",
            "progress": 41,
            "progress_max": 88,
            **valid_estimate_fields,
        }

    def test__given_invalid_stage_fields__then_still_reads_the_estimates(self):
        # The stage fields are dropped together, as before; the estimate
        # fields are read on their own, so they stay.
        run_progress = SimulationRunProgress.from_status(
            {
                "status": "running",
                "stage": "reform",
                "progress": 150,
                **MOCK_RUNTIME_ESTIMATE_FIELDS,
            }
        )

        assert run_progress.to_dict() == MOCK_RUNTIME_ESTIMATE_FIELDS

    def test__given_only_invalid_estimate_fields__then_has_no_run_progress(self):
        run_progress = SimulationRunProgress.from_status(
            {
                "status": "running",
                "elapsed_seconds": -4.0,
                "estimate_sample_count": "many",
            }
        )

        assert run_progress is None
