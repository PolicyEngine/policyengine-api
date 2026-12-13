"""HTTP contract of the user-household associations a user-report association links.

``/v2/user-reports/{user_report_id}/households`` lists and adds the rows
linking the owner's user-household associations to one of their
society-wide user-report associations; ``.../households/{link_id}`` sets a
row's current run and deletes it. The service is a recording fake here; the
SQLite and PostgreSQL tests run the real one.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from policyengine_api.data.v2.settings import V2ConfigurationError
from policyengine_api.services.v2.associations.validators import (
    AssociationLinkNotFoundError,
    AssociationReferenceConflictError,
)
from policyengine_api.services.v2.household_calculations.validators import (
    HouseholdCalculationVariablesUnknownError,
)
from policyengine_api.services.v2.households.validators import HouseholdNotFoundError
from policyengine_api.services.v2.identity.validators import (
    StandardUserRequiresSignInError,
)
from policyengine_api.services.v2.simulation_service.types import (
    SimulationServiceInternalError,
    SimulationServiceInvalidRequestError,
    SimulationServiceUnavailableError,
)
from policyengine_api.services.v2.stored_reports.validators import (
    CreatedReportUnreadableError,
    ReportRunNotRecordedError,
    ReportStorageError,
)
from policyengine_api.services.v2.user_report_households.types import (
    HouseholdCopyRefusedError,
    UserReportHouseholdCreation,
    UserReportHouseholdRead,
)
from policyengine_api.services.v2.user_report_households.validators import (
    UserReportHouseholdConflictError,
    UserReportHouseholdNotFoundError,
)
from policyengine_api.services.v2.user_reports.validators import (
    UserReportNotFoundError,
)
from tests.unit.v2.user_route_support import (
    CREATED_AT,
    PRINCIPAL,
    RecordingService,
    user_route_client,
)

USER_REPORT_ID = UUID("5a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d")
USER_HOUSEHOLD_ID = UUID("6b2c3d4e-5f6a-4b7c-9d8e-0f1a2b3c4d5e")
LINK_ID = UUID("7c3d4e5f-6a7b-4c8d-8e9f-1a2b3c4d5e6f")
REPORT_ID = UUID("8d4e5f6a-7b8c-4d9e-9f0a-2b3c4d5e6f7a")
HOUSEHOLD_ID = UUID("9e5f6a7b-8c9d-4e0f-8a1b-3c4d5e6f7a8b")
RUN_ID = UUID("0f6a7b8c-9d0e-4f1a-9b2c-4d5e6f7a8b9c")
LINKS = f"/v2/user-reports/{USER_REPORT_ID}/households"
LINK = f"{LINKS}/{LINK_ID}"
USER_REPORT = f"/v2/user-reports/{USER_REPORT_ID}"
USER_HOUSEHOLD = f"/v2/user-households/{USER_HOUSEHOLD_ID}"
COUNTRY = "?country_id=us"


def link_read(**changes: Any) -> UserReportHouseholdRead:
    values: dict[str, Any] = {
        "id": LINK_ID,
        "user_report_id": USER_REPORT_ID,
        "user_household_id": USER_HOUSEHOLD_ID,
        "year": 2026,
        "report_id": REPORT_ID,
        "household_id": HOUSEHOLD_ID,
        "current_run_id": RUN_ID,
        "created_at": CREATED_AT,
        "updated_at": CREATED_AT + timedelta(seconds=1),
    }
    return UserReportHouseholdRead(**{**values, **changes})


def link_item_json() -> dict[str, Any]:
    return {
        "id": str(LINK_ID),
        "user_report_id": str(USER_REPORT_ID),
        "user_household_id": str(USER_HOUSEHOLD_ID),
        "year": 2026,
        "report_id": str(REPORT_ID),
        "household_id": str(HOUSEHOLD_ID),
        "current_run_id": str(RUN_ID),
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:01Z",
    }


def answer(name: str, _arguments: dict[str, Any]) -> Any:
    """Answer each service method as the real service would for one row."""
    if name == "list_user_report_households":
        return (link_read(),)
    if name == "create_user_report_household":
        return UserReportHouseholdCreation(item=link_read(), created=True)
    if name == "delete_user_report_household":
        return None
    return link_read()


def links_client(
    service: RecordingService | None = None,
) -> tuple[Any, RecordingService]:
    links = service or RecordingService(answer)
    client, _flask_calls = user_route_client(
        v2_user_report_household_service_factory=lambda: links
    )
    return client, links


def link_body(**changes: Any) -> dict[str, Any]:
    return {"user_household_id": str(USER_HOUSEHOLD_ID), **changes}


def test_a_link_is_added_for_the_session_user() -> None:
    client, links = links_client()

    response = client.post(
        f"{LINKS}{COUNTRY}",
        json=link_body(year=2026, variables=["household_net_income"]),
    )

    assert response.status_code == 201, response.text
    assert response.json() == {
        "status": "ok",
        "message": None,
        "result": {"item": link_item_json()},
    }
    [(name, arguments)] = links.calls
    assert name == "create_user_report_household"
    assert arguments["principal"] == PRINCIPAL
    assert arguments["country_id"] == "us"
    assert arguments["user_report_id"] == USER_REPORT_ID
    link_input = arguments["link_input"]
    assert link_input.user_household_id == USER_HOUSEHOLD_ID
    assert link_input.year == 2026
    assert link_input.variables == ["household_net_income"]
    assert link_input.copy_into_year is False


def test_a_link_already_stored_answers_200() -> None:
    service = RecordingService(
        lambda _name, _arguments: UserReportHouseholdCreation(
            item=link_read(), created=False
        )
    )
    client, _links = links_client(service)

    response = client.post(f"{LINKS}{COUNTRY}", json=link_body())

    assert response.status_code == 200, response.text
    assert response.json()["result"]["item"] == link_item_json()


def test_the_body_may_ask_to_copy_the_household_into_the_links_year() -> None:
    client, links = links_client()

    response = client.post(
        f"{LINKS}{COUNTRY}", json=link_body(year=None, copy_into_year=True)
    )

    assert response.status_code == 201, response.text
    link_input = links.calls[0][1]["link_input"]
    assert link_input.year is None
    assert link_input.variables is None
    assert link_input.copy_into_year is True


def test_the_links_are_listed() -> None:
    client, links = links_client()

    response = client.get(f"{LINKS}{COUNTRY}")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "status": "ok",
        "message": None,
        "result": {"items": [link_item_json()]},
    }
    assert links.calls == [
        (
            "list_user_report_households",
            {
                "principal": PRINCIPAL,
                "country_id": "us",
                "user_report_id": USER_REPORT_ID,
            },
        )
    ]


def test_a_patch_sets_the_links_current_run() -> None:
    client, links = links_client()

    response = client.patch(f"{LINK}{COUNTRY}", json={"current_run_id": str(RUN_ID)})

    assert response.status_code == 200, response.text
    assert response.json()["result"]["item"] == link_item_json()
    [(name, arguments)] = links.calls
    assert name == "patch_user_report_household"
    assert arguments["principal"] == PRINCIPAL
    assert arguments["country_id"] == "us"
    assert arguments["user_report_id"] == USER_REPORT_ID
    assert arguments["link_id"] == LINK_ID
    assert arguments["link_input"].current_run_id == RUN_ID


def test_a_delete_answers_204() -> None:
    client, links = links_client()

    response = client.delete(f"{LINK}{COUNTRY}")

    assert response.status_code == 204, response.text
    assert response.content == b""
    assert links.calls == [
        (
            "delete_user_report_household",
            {
                "principal": PRINCIPAL,
                "country_id": "us",
                "user_report_id": USER_REPORT_ID,
                "link_id": LINK_ID,
            },
        )
    ]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"user_household_id": "not-a-uuid"},
        link_body(user_id=str(USER_REPORT_ID)),
        link_body(year=1899),
        link_body(year=2201),
        link_body(variables=[]),
        link_body(variables=["household_net_income", "household_net_income"]),
        link_body(copy_into_year="yes"),
    ],
)
def test_a_body_outside_the_schema_is_refused_before_the_service(
    body: dict[str, Any],
) -> None:
    client, links = links_client()

    response = client.post(f"{LINKS}{COUNTRY}", json=body)

    assert response.status_code == 422, response.text
    assert links.calls == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"current_run_id": None},
        {"current_run_id": "not-a-uuid"},
        {"current_run_id": str(RUN_ID), "report_id": str(REPORT_ID)},
    ],
)
def test_a_patch_outside_the_schema_is_refused_before_the_service(
    body: dict[str, Any],
) -> None:
    client, links = links_client()

    response = client.patch(f"{LINK}{COUNTRY}", json=body)

    assert response.status_code == 422, response.text
    assert links.calls == []


def test_a_request_without_a_country_is_refused() -> None:
    client, links = links_client()

    responses = [
        client.get(LINKS),
        client.post(LINKS, json=link_body()),
        client.patch(LINK, json={"current_run_id": str(RUN_ID)}),
        client.delete(LINK),
    ]

    assert [response.status_code for response in responses] == [422] * 4
    assert links.calls == []


def test_a_long_list_of_variables_fits_the_request_limit() -> None:
    """A body may hold more than the 256 KiB other user writes take, up to 1 MiB."""
    client, links = links_client()
    variables = [f"variable_{index:04d}_{'x' * 40}" for index in range(5_000)]

    within = client.post(f"{LINKS}{COUNTRY}", json=link_body(variables=variables))
    over = client.post(
        f"{LINKS}{COUNTRY}",
        content=b'{"user_household_id": "' + b"x" * (1024 * 1024) + b'"}',
        headers={"content-type": "application/json"},
    )

    assert within.status_code == 201, within.text
    assert over.status_code == 413
    assert len(links.calls) == 1


@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (UserReportNotFoundError("user-report association was not found"), 404),
        (AssociationLinkNotFoundError("user-household association was not found"), 422),
        (HouseholdCopyRefusedError("inputs for more than one year"), 422),
        (UserReportHouseholdConflictError("names an economy report of 2026"), 409),
        (IntegrityError("secret", {}, Exception("credential")), 409),
        (HouseholdNotFoundError("household was not found"), 404),
        (SimulationServiceInvalidRequestError("policy sets no parameter"), 422),
        (SimulationServiceInternalError("the service failed"), 502),
        (SimulationServiceUnavailableError("unavailable"), 503),
        (ReportStorageError("secret"), 503),
        (V2ConfigurationError("postgresql://secret"), 503),
        (SQLAlchemyError("secret"), 503),
        (RuntimeError("credential"), 500),
    ],
)
def test_adding_a_link_answers_each_failure(error: Exception, status_code: int) -> None:
    service = RecordingService(answer)
    service.error = error
    client, _links = links_client(service)

    response = client.post(f"{LINKS}{COUNTRY}", json=link_body())

    assert response.status_code == status_code, response.text
    assert response.json()["status"] == "error"
    assert "secret" not in response.text
    assert "credential" not in response.text


def test_a_browser_credential_naming_a_signed_in_user_answers_401() -> None:
    service = RecordingService(answer)
    service.error = StandardUserRequiresSignInError("sign in")
    client, _links = links_client(service)

    responses = [
        client.get(f"{LINKS}{COUNTRY}"),
        client.post(f"{LINKS}{COUNTRY}", json=link_body()),
        client.patch(f"{LINK}{COUNTRY}", json={"current_run_id": str(RUN_ID)}),
        client.delete(f"{LINK}{COUNTRY}"),
    ]

    assert [response.status_code for response in responses] == [401] * 4
    assert all(
        response.headers["www-authenticate"].startswith("Bearer")
        for response in responses
    )


def test_a_created_report_that_cannot_be_read_back_answers_502_naming_it() -> None:
    service = RecordingService(answer)
    service.error = CreatedReportUnreadableError(
        report_id=REPORT_ID, run_id=RUN_ID, country_id="us"
    )
    client, _links = links_client(service)

    response = client.post(f"{LINKS}{COUNTRY}", json=link_body())

    assert response.status_code == 502
    body = response.json()
    assert body["status"] == "error"
    assert (body["report_id"], body["run_id"]) == (str(REPORT_ID), str(RUN_ID))


def test_a_run_whose_request_was_not_recorded_answers_503_naming_it() -> None:
    service = RecordingService(answer)
    service.error = ReportRunNotRecordedError(
        report_id=REPORT_ID, run_id=RUN_ID, country_id="us"
    )
    client, _links = links_client(service)

    response = client.post(f"{LINKS}{COUNTRY}", json=link_body())

    assert response.status_code == 503
    body = response.json()
    assert (body["report_id"], body["run_id"]) == (str(REPORT_ID), str(RUN_ID))


def test_a_report_the_unavailable_service_created_answers_503_naming_it() -> None:
    service = RecordingService(answer)
    service.error = SimulationServiceUnavailableError(
        "unavailable", created_record_id=REPORT_ID
    )
    client, _links = links_client(service)

    response = client.post(f"{LINKS}{COUNTRY}", json=link_body())

    assert response.status_code == 503
    assert response.json()["report_id"] == str(REPORT_ID)


@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (UserReportNotFoundError("user-report association was not found"), 404),
        (UserReportHouseholdNotFoundError("link was not found"), 404),
        (UserReportHouseholdConflictError("not a run of the link's report"), 409),
        (SQLAlchemyError("secret"), 503),
        (RuntimeError("credential"), 500),
    ],
)
def test_reading_changing_and_deleting_links_answer_each_failure(
    error: Exception, status_code: int
) -> None:
    service = RecordingService(answer)
    service.error = error
    client, _links = links_client(service)

    responses = [
        client.get(f"{LINKS}{COUNTRY}"),
        client.patch(f"{LINK}{COUNTRY}", json={"current_run_id": str(RUN_ID)}),
        client.delete(f"{LINK}{COUNTRY}"),
    ]

    assert [response.status_code for response in responses] == [status_code] * 3
    assert "secret" not in "".join(response.text for response in responses)


def test_the_openapi_document_publishes_the_four_routes() -> None:
    client, _links = links_client()

    schema = client.get("/v2/openapi.json").json()

    collection = schema["paths"]["/v2/user-reports/{user_report_id}/households"]
    detail = schema["paths"]["/v2/user-reports/{user_report_id}/households/{link_id}"]
    assert set(collection) >= {"get", "post"}
    assert set(detail) >= {"patch", "delete"}
    assert {"201", "200", "404", "409", "422", "502", "503"} <= set(
        collection["post"]["responses"]
    )
    schemas = schema["components"]["schemas"]
    assert set(schemas["UserReportHouseholdItem"]["required"]) == {
        "id",
        "user_report_id",
        "user_household_id",
        "year",
        "report_id",
        "household_id",
        "current_run_id",
        "created_at",
        "updated_at",
    }
    create = schemas["UserReportHouseholdCreateRequest"]
    assert create["additionalProperties"] is False
    assert set(create["properties"]) == {
        "user_household_id",
        "year",
        "variables",
        "copy_into_year",
    }
    assert create["required"] == ["user_household_id"]
    patch = schemas["UserReportHouseholdPatchRequest"]
    assert patch["additionalProperties"] is False
    assert patch["required"] == ["current_run_id"]


def moving_patches(error: Exception) -> list[Any]:
    """PATCH both associations to name another record; the service raises ``error``."""
    service = RecordingService()
    service.error = error
    client, _flask_calls = user_route_client(
        v2_user_report_service_factory=lambda: service,
        v2_user_household_service_factory=lambda: service,
    )
    return [
        client.patch(f"{USER_REPORT}{COUNTRY}", json={"report_id": str(REPORT_ID)}),
        client.patch(
            f"{USER_HOUSEHOLD}{COUNTRY}", json={"household_id": str(HOUSEHOLD_ID)}
        ),
    ]


@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (HouseholdCopyRefusedError("inputs for more than one year"), 422),
        (SimulationServiceInvalidRequestError("policy sets no parameter"), 422),
        (HouseholdNotFoundError("household was not found"), 404),
        (SimulationServiceInternalError("the service failed"), 502),
        (SimulationServiceUnavailableError("unavailable"), 503),
        (ReportStorageError("secret"), 503),
    ],
)
def test_a_patch_moving_links_answers_household_report_failures_as_linking_does(
    error: Exception, status_code: int
) -> None:
    responses = moving_patches(error)

    assert [response.status_code for response in responses] == [status_code] * 2
    assert all(response.json()["status"] == "error" for response in responses)
    assert "secret" not in "".join(response.text for response in responses)


def test_a_patch_moving_links_names_the_unknown_variables_of_a_household_report() -> (
    None
):
    responses = moving_patches(HouseholdCalculationVariablesUnknownError(("a_var",)))

    assert [response.status_code for response in responses] == [422] * 2
    assert all(
        response.json()["code"] == "unknown_variables"
        and response.json()["unknown_variables"] == ["a_var"]
        for response in responses
    )


@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (UserReportHouseholdConflictError("names a household report"), 409),
        (AssociationReferenceConflictError("names both"), 400),
        (UserReportNotFoundError("user-report association was not found"), 404),
        (AssociationLinkNotFoundError("user policy was not found"), 422),
        (IntegrityError("secret", {}, Exception("credential")), 409),
        (V2ConfigurationError("postgresql://secret"), 503),
        (SQLAlchemyError("secret"), 503),
        (RuntimeError("credential"), 500),
    ],
)
def test_a_patch_answers_every_other_failure_as_before(
    error: Exception, status_code: int
) -> None:
    responses = moving_patches(error)

    assert [response.status_code for response in responses] == [status_code] * 2
    assert "secret" not in "".join(response.text for response in responses)
    assert "credential" not in "".join(response.text for response in responses)


def test_a_patch_by_a_browser_credential_naming_a_signed_in_user_answers_401() -> None:
    responses = moving_patches(StandardUserRequiresSignInError("sign in"))

    assert [response.status_code for response in responses] == [401] * 2
    assert all(
        response.headers["www-authenticate"].startswith("Bearer")
        for response in responses
    )


def test_a_household_report_a_move_created_is_named_when_it_fails_after_creation() -> (
    None
):
    unreadable = moving_patches(
        CreatedReportUnreadableError(
            report_id=REPORT_ID, run_id=RUN_ID, country_id="us"
        )
    )
    not_recorded = moving_patches(
        ReportRunNotRecordedError(report_id=REPORT_ID, run_id=RUN_ID, country_id="us")
    )
    run_failed = moving_patches(
        SimulationServiceUnavailableError("unavailable", created_record_id=REPORT_ID)
    )

    assert [response.status_code for response in unreadable] == [502] * 2
    assert [response.status_code for response in not_recorded] == [503] * 2
    assert [response.status_code for response in run_failed] == [503] * 2
    for response in [*unreadable, *not_recorded]:
        body = response.json()
        assert (body["report_id"], body["run_id"]) == (str(REPORT_ID), str(RUN_ID))
    assert all(
        response.json()["report_id"] == str(REPORT_ID) for response in run_failed
    )


def test_the_openapi_document_describes_the_moves_of_both_patch_routes() -> None:
    client, _links = links_client()

    schema = client.get("/v2/openapi.json").json()

    for path in (
        "/v2/user-reports/{association_id}",
        "/v2/user-households/{association_id}",
    ):
        operation = schema["paths"][path]["patch"]
        assert "household report" in operation["description"], path
        assert {"409", "422", "502", "503"} <= set(operation["responses"]), path
        assert "link" in operation["responses"]["409"]["description"], path
        assert "link" in operation["responses"]["502"]["description"], path
