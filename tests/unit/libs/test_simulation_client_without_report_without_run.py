"""API v1 loads with a simulation client release that lacks the run-free report create.

``policyengine-api-simulation-client`` gains ``create_report_without_run``
only in the release published after the simulation service's
``POST /reports/without-run`` (PolicyEngine/policyengine-sim-api#1167)
deploys. Until API v1 pins that release, API v1's simulation modules must
load without it.
"""

from __future__ import annotations

import os
import subprocess
import sys

from policyengine_api.constants import REPO

# The generated operation the pinned release may lack.
REPORT_WITHOUT_RUN_OPERATION = (
    "policyengine_api_simulation_client.api.default.create_report_without_run"
)
# Settings API v1's simulation client reads when loaded, which the new
# process gets only as this test sets them.
SIMULATION_SETTINGS = (
    "GATEWAY_AUTH_ISSUER",
    "GATEWAY_AUTH_AUDIENCE",
    "GATEWAY_AUTH_CLIENT_ID",
    "GATEWAY_AUTH_CLIENT_SECRET",
    "GATEWAY_AUTH_CLIENT_SECRET_RESOURCE",
    "GATEWAY_AUTH_REQUIRED",
    "SIM_ENTRYPOINT",
    "OLD_SIMULATION_GATEWAY_URL",
    "SIMULATION_ENTRYPOINT_URL",
)


def test_api_v1_simulation_modules_load_without_the_run_free_report_create() -> None:
    import_check = (
        "import sys\n"
        "class RefuseReportWithoutRun:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        f"        if name == {REPORT_WITHOUT_RUN_OPERATION!r}:\n"
        "            raise ModuleNotFoundError(name)\n"
        "        return None\n"
        "sys.meta_path.insert(0, RefuseReportWithoutRun())\n"
        "import policyengine_api.libs.simulation_service_operations\n"
        "import policyengine_api.libs.simulation_reports\n"
        "import policyengine_api.libs.simulation_reports_without_runs\n"
        "print('loaded')\n"
    )
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in SIMULATION_SETTINGS
    }

    result = subprocess.run(
        [sys.executable, "-c", import_check],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
        env={
            **environment,
            "SIM_ENTRYPOINT": "cloud_run_simulation_entrypoint",
            "SIMULATION_ENTRYPOINT_URL": "https://simulation.example.test",
        },
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == "loaded\n"
