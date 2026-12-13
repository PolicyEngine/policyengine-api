"""The saved-report routes take and answer a saved report's current run.

``current_run_id`` names the run of its report a saved report's page shows:
a report run, or a budget window's budget-window run. The owner's writes take
it, null clearing it, and the owner's reads and the shared read answer it.
"""

from __future__ import annotations

from uuid import UUID

from tests.unit.v2.user_route_support import RecordingService, user_route_client

RUN_ID = UUID("0b6c7d8e-9f0a-4b1c-8d2e-3f4a5b6c7d8e")
SAVED_REPORT_ID = UUID("1c2d3e4f-5a6b-4c7d-8e9f-0a1b2c3d4e5f")


def test_the_openapi_document_types_the_current_run_on_every_saved_report_model() -> (
    None
):
    client, _flask_calls = user_route_client()

    schemas = client.get("/v2/openapi.json").json()["components"]["schemas"]

    for schema_name in (
        "UserReportItem",
        "SharedUserReportItem",
        "UserReportCreateRequest",
        "UserReportPatchRequest",
    ):
        current_run = schemas[schema_name]["properties"].get("current_run_id")
        assert current_run is not None, schema_name
        # A UUID or null; the request models' UUID type also carries a description.
        assert {
            (option.get("type"), option.get("format"))
            for option in current_run["anyOf"]
        } == {("string", "uuid"), ("null", None)}, schema_name
    for schema_name in ("UserReportItem", "SharedUserReportItem"):
        assert "current_run_id" in schemas[schema_name]["required"], schema_name


def test_a_patch_of_only_the_current_run_reaches_the_service() -> None:
    reports = RecordingService()
    client, _flask_calls = user_route_client(
        v2_user_report_service_factory=lambda: reports
    )

    for current_run_id in (str(RUN_ID), None):
        client.patch(
            f"/v2/user-reports/{SAVED_REPORT_ID}?country_id=us",
            json={"current_run_id": current_run_id},
        )

    assert [name for name, _arguments in reports.calls] == [
        "patch_user_report",
        "patch_user_report",
    ]
    sent = [arguments["association_input"] for _name, arguments in reports.calls]
    assert [update.model_fields_set for update in sent] == [{"current_run_id"}] * 2
    assert [update.current_run_id for update in sent] == [RUN_ID, None]


def test_the_saved_report_writes_document_the_current_run_refusal() -> None:
    client, _flask_calls = user_route_client()

    paths = client.get("/v2/openapi.json").json()["paths"]

    for method in ("post", "patch"):
        path = (
            "/v2/user-reports"
            if method == "post"
            else "/v2/user-reports/{association_id}"
        )
        answer = paths[path][method]["responses"]["400"]
        assert "current_run_id" in answer["description"], method
