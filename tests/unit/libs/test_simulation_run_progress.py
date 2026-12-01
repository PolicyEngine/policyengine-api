"""Unit tests for reading a running job's stage fields, expected and elapsed times.

``SimulationRunProgress.from_status`` reads the optional fields the
Simulation Entrypoint adds to ``GET /jobs/{job_id}`` for a running job. The
tests of how ``SimulationAPIModal`` polls a job are in
``test_simulation_entrypoint.py``.
"""

import pytest

from policyengine_api.libs.simulation_entrypoint import SimulationRunProgress
from tests.fixtures.libs.simulation_entrypoint import (
    MOCK_EXPECTED_AND_ELAPSED_TIME_FIELDS,
)

STAGE_FIELDS = {"stage": "simulating", "progress": 41, "progress_max": 88}
ELAPSED_TIME_FIELD_NAMES = ("elapsed_seconds", "stage_elapsed_seconds")
MEASURED_PLAN_DURATION_FIELD_NAMES = (
    "expected_duration_seconds",
    "expected_duration_p90_seconds",
    "stage_expected_seconds",
)
MEASURED_PLAN_FIELD_NAMES = (
    *MEASURED_PLAN_DURATION_FIELD_NAMES,
    "estimate_sample_count",
)
INVALID_DURATIONS = (
    -1.0,
    float("inf"),
    float("-inf"),
    float("nan"),
    "four minutes",
    {"seconds": 3},
)
INVALID_SAMPLE_COUNTS = (0, -3, 12.5, "many")


def _fields_without(fields: dict, left_out_names: set[str]) -> dict:
    return {
        field_name: value
        for field_name, value in fields.items()
        if field_name not in left_out_names
    }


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

    def test__given_whole_number_durations__then_reads_them(self):
        run_progress = SimulationRunProgress.from_status(
            {
                "status": "running",
                "expected_duration_seconds": 412,
                "elapsed_seconds": 95,
            }
        )

        assert run_progress.to_dict() == {
            "expected_duration_seconds": 412.0,
            "elapsed_seconds": 95.0,
        }

    def test__given_a_whole_number_float_sample_count__then_reads_the_plan_fields(
        self,
    ):
        # JSON doesn't tell 128 from 128.0, so a sample count written as a
        # float with no fraction is still a count.
        run_progress = SimulationRunProgress.from_status(
            {
                "status": "running",
                **MOCK_EXPECTED_AND_ELAPSED_TIME_FIELDS,
                "estimate_sample_count": 128.0,
            }
        )

        assert run_progress.to_dict() == {
            **MOCK_EXPECTED_AND_ELAPSED_TIME_FIELDS,
            "estimate_sample_count": 128,
        }

    @pytest.mark.parametrize(
        ("invalid_field", "invalid_value"),
        [
            pytest.param(field_name, value, id=f"{field_name}={value!r}")
            for field_name in ELAPSED_TIME_FIELD_NAMES
            for value in INVALID_DURATIONS
        ],
    )
    def test__given_one_invalid_elapsed_time__then_leaves_out_only_that_field(
        self, invalid_field, invalid_value
    ):
        run_progress = SimulationRunProgress.from_status(
            {
                "status": "running",
                **STAGE_FIELDS,
                **MOCK_EXPECTED_AND_ELAPSED_TIME_FIELDS,
                invalid_field: invalid_value,
            }
        )

        assert run_progress.to_dict() == {
            **STAGE_FIELDS,
            **_fields_without(MOCK_EXPECTED_AND_ELAPSED_TIME_FIELDS, {invalid_field}),
        }

    @pytest.mark.parametrize(
        ("invalid_field", "invalid_value"),
        [
            pytest.param(field_name, value, id=f"{field_name}={value!r}")
            for field_name in MEASURED_PLAN_DURATION_FIELD_NAMES
            for value in INVALID_DURATIONS
        ]
        + [
            pytest.param(
                "estimate_sample_count", value, id=f"estimate_sample_count={value!r}"
            )
            for value in INVALID_SAMPLE_COUNTS
        ],
    )
    def test__given_one_invalid_measured_plan_field__then_leaves_out_the_plan_fields(
        self, invalid_field, invalid_value
    ):
        # The gateway sends the expected durations and the sample count
        # together, from one measured plan, so they are relayed together.
        run_progress = SimulationRunProgress.from_status(
            {
                "status": "running",
                **STAGE_FIELDS,
                **MOCK_EXPECTED_AND_ELAPSED_TIME_FIELDS,
                invalid_field: invalid_value,
            }
        )

        assert run_progress.to_dict() == {
            **STAGE_FIELDS,
            **_fields_without(
                MOCK_EXPECTED_AND_ELAPSED_TIME_FIELDS, set(MEASURED_PLAN_FIELD_NAMES)
            ),
        }

    def test__given_invalid_stage_fields__then_still_reads_expected_and_elapsed_times(
        self,
    ):
        # The stage fields are dropped together, as before; the expected and
        # elapsed times are read apart from them, so they stay.
        run_progress = SimulationRunProgress.from_status(
            {
                "status": "running",
                "stage": "reform",
                "progress": 150,
                **MOCK_EXPECTED_AND_ELAPSED_TIME_FIELDS,
            }
        )

        assert run_progress.to_dict() == MOCK_EXPECTED_AND_ELAPSED_TIME_FIELDS

    def test__given_only_invalid_expected_and_elapsed_times__then_has_no_run_progress(
        self,
    ):
        run_progress = SimulationRunProgress.from_status(
            {
                "status": "running",
                "elapsed_seconds": -4.0,
                "estimate_sample_count": "many",
            }
        )

        assert run_progress is None
