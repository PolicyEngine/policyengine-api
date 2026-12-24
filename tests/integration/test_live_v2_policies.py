"""Live staging checks for native v2 policies and user-owned resources.

The staging deployment runs this module against the tagged Cloud Run
candidate. Every request carries the CI server credential in
``Authorization`` (the ``api_client`` fixture), so the signed-in and
signed-out users are forwarded as a PolicyEngine server forwards them.
Signed-in routes use a dedicated staging Auth0 test user whose access token is
obtained through the staging-only CI application's password grant and sent in
``PolicyEngine-User-Authorization``. Signed-out checks send a fresh random
UUID per run in the ``PolicyEngine-Unauthenticated-User`` header. Every
user credential comes from the GitHub ``staging`` environment:

- ``STAGING_AUTH0_TEST_DOMAIN``: Auth0 domain issuing tokens whose ``iss``
  matches the staging ``PUBLIC_API_AUTH_ISSUER`` (variable);
- ``STAGING_AUTH0_TEST_AUDIENCE``: the Public API resource server identifier,
  equal to ``PUBLIC_API_AUTH_AUDIENCE`` (variable);
- ``STAGING_AUTH0_TEST_CLIENT_ID`` / ``STAGING_AUTH0_TEST_CLIENT_SECRET``: the
  CI application with the password grant enabled (secrets);
- ``STAGING_AUTH0_TEST_USERNAME`` / ``STAGING_AUTH0_TEST_PASSWORD``: the test
  user (secrets);
- ``STAGING_AUTH0_TEST_REALM`` (optional variable): a database connection name
  for the password-realm grant when the tenant has no default directory.

Missing settings fail the run instead of skipping it: the signed-in routes are
a staging deployment gate. The module never prints a token or credential. It
starts and ends by deleting the test user's PolicyEngine account, so staging
must not configure the Auth0 Management API deletion for this user's tenant
(``AUTH0_MANAGEMENT_*``), or the CI user would be removed from Auth0.
"""

from __future__ import annotations

import os
from typing import NamedTuple
from uuid import uuid4

import httpx
import pytest

from policyengine_api.query_parameters import MAXIMUM_QUERY_LIMIT
from tests.fixtures.integration.live_household_calculations import (
    LiveHousehold,
    store_household,
)
from tests.integration.deployed_api_credentials import forwarded_user_headers

AUTH0_ENVIRONMENT = (
    "STAGING_AUTH0_TEST_DOMAIN",
    "STAGING_AUTH0_TEST_AUDIENCE",
    "STAGING_AUTH0_TEST_CLIENT_ID",
    "STAGING_AUTH0_TEST_CLIENT_SECRET",
    "STAGING_AUTH0_TEST_USERNAME",
    "STAGING_AUTH0_TEST_PASSWORD",
)
UNKNOWN_LEGACY_ID = 9_007_199_254_740_000
UNKNOWN_HOUSEHOLD_ID = "00000000-0000-0000-0000-000000000000"
COUNTRY_ID = "us"
UNAUTHENTICATED_USER_HEADER = "PolicyEngine-Unauthenticated-User"


def _staging_user_token() -> str:
    values = {name: os.environ.get(name, "").strip() for name in AUTH0_ENVIRONMENT}
    missing = [name for name, value in values.items() if not value]
    if missing:
        msg = (
            "The live signed-in route checks require staging Auth0 test "
            f"settings: {', '.join(missing)}"
        )
        raise RuntimeError(msg)
    domain = values["STAGING_AUTH0_TEST_DOMAIN"].removeprefix("https://").rstrip("/")
    form = {
        "grant_type": "password",
        "username": values["STAGING_AUTH0_TEST_USERNAME"],
        "password": values["STAGING_AUTH0_TEST_PASSWORD"],
        "audience": values["STAGING_AUTH0_TEST_AUDIENCE"],
        "client_id": values["STAGING_AUTH0_TEST_CLIENT_ID"],
        "client_secret": values["STAGING_AUTH0_TEST_CLIENT_SECRET"],
        "scope": "openid",
    }
    realm = os.environ.get("STAGING_AUTH0_TEST_REALM", "").strip()
    if realm:
        form["grant_type"] = "http://auth0.com/oauth/grant-type/password-realm"
        form["realm"] = realm
    response = httpx.post(f"https://{domain}/oauth/token", data=form, timeout=30.0)
    if response.status_code != 200:
        msg = f"Staging Auth0 password grant failed: HTTP {response.status_code}"
        raise RuntimeError(msg)
    token = response.json().get("access_token")
    if not isinstance(token, str) or not token:
        msg = "Staging Auth0 password grant returned no access token"
        raise RuntimeError(msg)
    return token


@pytest.fixture
def user_headers(api_base_url: str) -> dict[str, str]:
    # Depending on api_base_url skips local runs before any token request.
    # Authorization holds the CI server credential, so the user's token is
    # forwarded beside it.
    del api_base_url
    return forwarded_user_headers(_staging_user_token())


def _one_catalog_item(api_client, resource: str) -> dict:
    response = api_client.get(
        f"/v2/{resource}",
        params={"country_id": COUNTRY_ID, "limit": 1},
    )
    assert response.status_code == 200, response.text[:500]
    items = response.json()["result"]["items"]
    assert len(items) == 1
    return items[0]


def _v1_id(api_client, path: str, body: dict, field: str) -> int:
    response = api_client.post(f"/{COUNTRY_ID}/{path}", json=body)
    assert response.status_code in {200, 201}, response.text[:500]
    value = response.json()["result"][field]
    assert isinstance(value, int)
    return value


def _create_v1_artifacts(api_client) -> dict[str, int]:
    """Create (or reuse deduplicated) v1 artifacts without running compute."""
    policy_id = _v1_id(api_client, "policy", {"data": {}}, "policy_id")
    household_id = _v1_id(
        api_client,
        "household",
        {"label": "Stage 12A live probe", "data": {}},
        "household_id",
    )
    simulation_id = _v1_id(
        api_client,
        "simulation",
        {
            "population_id": COUNTRY_ID,
            "population_type": "geography",
            "policy_id": policy_id,
        },
        "id",
    )
    report_id = _v1_id(
        api_client,
        "report",
        {"simulation_1_id": simulation_id, "simulation_2_id": None, "year": "2026"},
        "id",
    )
    return {
        "policy": policy_id,
        "household": household_id,
        "simulation": simulation_id,
        "report": report_id,
    }


def _delete_account(api_client, headers: dict[str, str]) -> None:
    response = api_client.delete(
        "/v2/me", params={"country_id": COUNTRY_ID}, headers=headers
    )
    assert response.status_code == 204, response.text[:500]


def _browser_headers() -> dict[str, str]:
    """Return headers for a fresh signed-out browser, whose UUID stays in them."""
    return {UNAUTHENTICATED_USER_HEADER: str(uuid4())}


def _save_policy(api_client, headers: dict[str, str], legacy_policy_id: int) -> dict:
    response = api_client.post(
        "/v2/user-policies",
        params={"country_id": COUNTRY_ID},
        headers=headers,
        json={
            "country_id": COUNTRY_ID,
            "legacy_policy_id": legacy_policy_id,
            "name": "Stage 12A signed-out reform",
        },
    )
    assert response.status_code == 201, response.text[:500]
    return response.json()["result"]["item"]


def _policy_ids(api_client, headers: dict[str, str]) -> set[str]:
    response = api_client.get(
        "/v2/user-policies",
        params={"country_id": COUNTRY_ID, "limit": MAXIMUM_QUERY_LIMIT},
        headers=headers,
    )
    assert response.status_code == 200, response.text[:500]
    return {item["id"] for item in response.json()["result"]["items"]}


def test_live_user_routes_reject_unauthenticated_requests(
    api_client, uncredentialed_api_client
) -> None:
    """Refuse a credentialed server that forwards no user, and a bare caller."""
    user_routes = (
        ("GET", "/v2/me"),
        ("GET", "/v2/me/export"),
        ("POST", "/v2/me/upgrade"),
        ("GET", "/v2/user-policies"),
        ("GET", "/v2/user-households"),
        ("GET", "/v2/user-simulations"),
        ("GET", "/v2/user-reports"),
    )
    for client in (api_client, uncredentialed_api_client):
        for method, path in user_routes:
            for headers in ({}, {UNAUTHENTICATED_USER_HEADER: "not-a-uuid"}):
                response = client.request(
                    method,
                    path,
                    params={"country_id": COUNTRY_ID, "user_id": str(uuid4())},
                    headers=headers,
                    json={} if method == "POST" else None,
                )
                assert response.status_code == 401, (path, response.text[:500])
                assert response.headers["www-authenticate"].startswith("Bearer")
                assert response.json()["status"] == "error"


def test_live_native_policy_resources_and_v2_policy_save(
    api_client,
    integration_probe_id: str,
    user_headers: dict[str, str],
) -> None:
    model = _one_catalog_item(api_client, "tax-benefit-models")
    parameter = _one_catalog_item(api_client, "parameters")
    policy_body = {
        "country_id": COUNTRY_ID,
        "tax_benefit_model_id": model["id"],
        "parameter_values": [
            {
                "parameter_id": parameter["id"],
                "value": f"stage12a-native-{integration_probe_id}",
                "start_date": "2026-01-01T00:00:00Z",
            }
        ],
    }
    created = api_client.post(
        "/v2/policies", params={"country_id": COUNTRY_ID}, json=policy_body
    )
    assert created.status_code == 201, created.text[:500]
    created_item = created.json()["result"]["item"]
    policy_id = created_item["id"]
    assert created_item["parameter_values"][0]["parameter_name"] == parameter["name"]

    repeated = api_client.post(
        "/v2/policies", params={"country_id": COUNTRY_ID}, json=policy_body
    )
    assert repeated.status_code == 200, repeated.text[:500]
    assert repeated.json()["result"]["item"]["id"] == policy_id
    detail = api_client.get(
        f"/v2/policies/{policy_id}", params={"country_id": COUNTRY_ID}
    )
    assert detail.status_code == 200, detail.text[:500]
    assert detail.json()["result"]["item"] == created_item
    collection = api_client.get(
        "/v2/policies",
        params={
            "country_id": COUNTRY_ID,
            "tax_benefit_model_id": model["id"],
            "limit": 1,
        },
    )
    assert collection.status_code == 200, collection.text[:500]
    assert set(collection.json()["result"]) == {"items", "offset", "limit", "has_more"}

    saved = api_client.post(
        "/v2/user-policies",
        params={"country_id": COUNTRY_ID},
        headers=user_headers,
        json={"country_id": COUNTRY_ID, "policy_id": policy_id, "name": "v2 save"},
    )
    assert saved.status_code == 201, saved.text[:500]
    saved_item = saved.json()["result"]["item"]
    assert saved_item["policy_id"] == policy_id
    assert saved_item["legacy_policy_id"] is None
    deleted = api_client.delete(
        f"/v2/user-policies/{saved_item['id']}",
        params={"country_id": COUNTRY_ID},
        headers=user_headers,
    )
    assert deleted.status_code == 204, deleted.text[:500]


class _SavedResource(NamedTuple):
    """A saved-item route, the field naming what it saves, and an unknown one."""

    path: str
    reference_field: str
    reference: int | str
    unknown_reference: int | str = UNKNOWN_LEGACY_ID
    unknown_status: int = 422


def _assert_saved_households_take_no_v1_reference(
    api_client,
    headers: dict[str, str],
    *,
    household_id: str,
    legacy_household_id: int,
) -> None:
    """Refuse a v1 household on create and update, leaving the row as it was."""
    params = {"country_id": COUNTRY_ID}
    path = "/v2/user-households"
    legacy_reference = {"legacy_household_id": legacy_household_id}
    refused = api_client.post(
        path,
        params=params,
        headers=headers,
        json={"country_id": COUNTRY_ID, **legacy_reference},
    )
    assert refused.status_code == 422, refused.text[:500]
    created = api_client.post(
        path,
        params=params,
        headers=headers,
        json={"country_id": COUNTRY_ID, "household_id": household_id},
    )
    assert created.status_code == 201, created.text[:500]
    item = created.json()["result"]["item"]
    assert item["legacy_household_id"] is None
    detail_path = f"{path}/{item['id']}"
    refused = api_client.patch(
        detail_path, params=params, headers=headers, json=legacy_reference
    )
    assert refused.status_code == 422, refused.text[:500]
    detail = api_client.get(detail_path, params=params, headers=headers)
    assert detail.status_code == 200, detail.text[:500]
    assert detail.json()["result"]["item"] == item


def _assert_saved_resource_lifecycle(
    api_client,
    headers: dict[str, str],
    saved: _SavedResource,
    *,
    name: str,
    user_id: str,
) -> None:
    """Save, reject an unknown id, read, list, describe and delete one record."""
    params = {"country_id": COUNTRY_ID}
    resource = saved.path
    reference = {saved.reference_field: saved.reference}
    created = api_client.post(
        f"/v2/{resource}",
        params=params,
        headers=headers,
        json={"country_id": COUNTRY_ID, **reference, "name": name},
    )
    assert created.status_code == 201, (resource, created.text[:500])
    item = created.json()["result"]["item"]
    assert item["user_id"] == user_id
    assert item[saved.reference_field] == saved.reference

    missing = api_client.post(
        f"/v2/{resource}",
        params=params,
        headers=headers,
        json={
            "country_id": COUNTRY_ID,
            saved.reference_field: saved.unknown_reference,
        },
    )
    assert missing.status_code == saved.unknown_status, (resource, missing.text[:500])

    detail_path = f"/v2/{resource}/{item['id']}"
    detail = api_client.get(detail_path, params=params, headers=headers)
    assert detail.status_code == 200, (resource, detail.text[:500])
    assert detail.json()["result"]["item"] == item
    listed = api_client.get(
        f"/v2/{resource}",
        params={**params, **reference},
        headers=headers,
    )
    assert listed.status_code == 200, (resource, listed.text[:500])
    assert item["id"] in {row["id"] for row in listed.json()["result"]["items"]}
    patched = api_client.patch(
        detail_path,
        params=params,
        headers=headers,
        json={"description": "Renamed by the live probe"},
    )
    assert patched.status_code == 200, (resource, patched.text[:500])
    assert patched.json()["result"]["item"]["description"] == (
        "Renamed by the live probe"
    )
    # User-simulation associations can't be archived; the other kinds can, and
    # brought back.
    if resource != "user-simulations":
        for archived in (True, False):
            archiving = api_client.patch(
                detail_path,
                params=params,
                headers=headers,
                json={"archived": archived},
            )
            assert archiving.status_code == 200, (resource, archiving.text[:500])
            assert archiving.json()["result"]["item"]["archived"] is archived
    deleted = api_client.delete(detail_path, params=params, headers=headers)
    assert deleted.status_code == 204, (resource, deleted.text[:500])
    absent = api_client.get(detail_path, params=params, headers=headers)
    assert absent.status_code == 404, (resource, absent.text[:500])


def _assert_export_links_the_saved_reform(
    api_client, headers: dict[str, str], legacy: dict[str, int], *, user_id: str
) -> None:
    """Save a reform and a report that links it, then check the account export."""
    params = {"country_id": COUNTRY_ID}
    policy = api_client.post(
        "/v2/user-policies",
        params=params,
        headers=headers,
        json={
            "country_id": COUNTRY_ID,
            "legacy_policy_id": legacy["policy"],
            "baseline": "current-law",
            "provenance": {"source": "manual"},
        },
    )
    assert policy.status_code == 201, policy.text[:500]
    policy_id = policy.json()["result"]["item"]["id"]
    report = api_client.post(
        "/v2/user-reports",
        params=params,
        headers=headers,
        json={
            "country_id": COUNTRY_ID,
            "legacy_report_id": legacy["report"],
            "user_policy_id": policy_id,
        },
    )
    assert report.status_code == 201, report.text[:500]
    report_id = report.json()["result"]["item"]["id"]

    exported = api_client.get("/v2/me/export", params=params, headers=headers)
    assert exported.status_code == 200, exported.text[:500]
    export = exported.json()["result"]
    assert export["user"]["id"] == user_id
    assert export["user"]["user_type"] == "standard"
    exported_report = next(row for row in export["reports"] if row["id"] == report_id)
    assert exported_report["user_policy_id"] == policy_id
    assert [row["id"] for row in export["policies"]] == [policy_id]


def _assert_signed_out_saving(
    api_client, browser: dict[str, str], legacy_policy_id: int
) -> dict:
    """Check a signed-out browser saves a policy without editing its account.

    Return the saved policy.
    """
    params = {"country_id": COUNTRY_ID}
    # Reads never create an unauthenticated user.
    absent = api_client.get("/v2/me", params=params, headers=browser)
    assert absent.status_code == 404, absent.text[:500]
    assert _policy_ids(api_client, browser) == set()

    saved = _save_policy(api_client, browser, legacy_policy_id)
    assert saved["user_id"] == browser[UNAUTHENTICATED_USER_HEADER]
    detail = api_client.get(
        f"/v2/user-policies/{saved['id']}",
        params=params,
        headers=browser,
    )
    assert detail.status_code == 200, detail.text[:500]
    assert detail.json()["result"]["item"] == saved
    me = api_client.get("/v2/me", params=params, headers=browser)
    assert me.status_code == 200, me.text[:500]
    assert me.json()["result"]["item"]["user_type"] == "unauthenticated"
    assert me.json()["result"]["item"]["primary_country"] is None
    edited = api_client.patch(
        "/v2/me",
        params=params,
        headers=browser,
        json={"first_name": "Signed out"},
    )
    assert edited.status_code == 403, edited.text[:500]
    return saved


def test_live_signed_in_user_lifecycle(
    api_client,
    integration_probe_id: str,
    user_headers: dict[str, str],
) -> None:
    params = {"country_id": COUNTRY_ID}
    # Start from a clean account in case an earlier run stopped midway.
    _delete_account(api_client, user_headers)
    try:
        me = api_client.get("/v2/me", params=params, headers=user_headers)
        assert me.status_code == 200, me.text[:500]
        me_item = me.json()["result"]["item"]
        user_id = me_item["id"]
        assert me_item["primary_country"] == COUNTRY_ID

        patched_me = api_client.patch(
            "/v2/me",
            params=params,
            headers=user_headers,
            json={"first_name": "Stage 12A", "last_name": None},
        )
        assert patched_me.status_code == 200, patched_me.text[:500]
        assert patched_me.json()["result"]["item"]["first_name"] == "Stage 12A"

        legacy = _create_v1_artifacts(api_client)
        household_id = store_household(
            api_client,
            LiveHousehold(
                name="stage-12a",
                country_id=COUNTRY_ID,
                people={"you": {"age": {"2026": 40}}},
            ),
        )
        for saved in (
            _SavedResource("user-policies", "legacy_policy_id", legacy["policy"]),
            _SavedResource(
                "user-households",
                "household_id",
                household_id,
                unknown_reference=UNKNOWN_HOUSEHOLD_ID,
                unknown_status=404,
            ),
            _SavedResource(
                "user-simulations", "legacy_simulation_id", legacy["simulation"]
            ),
            _SavedResource("user-reports", "legacy_report_id", legacy["report"]),
        ):
            _assert_saved_resource_lifecycle(
                api_client,
                user_headers,
                saved,
                name=f"Stage 12A {saved.path} {integration_probe_id}",
                user_id=user_id,
            )

        _assert_saved_households_take_no_v1_reference(
            api_client,
            user_headers,
            household_id=household_id,
            legacy_household_id=legacy["household"],
        )
        _assert_export_links_the_saved_reform(
            api_client, user_headers, legacy, user_id=user_id
        )

        _delete_account(api_client, user_headers)
        reprovisioned = api_client.get("/v2/me", params=params, headers=user_headers)
        assert reprovisioned.status_code == 200, reprovisioned.text[:500]
        assert reprovisioned.json()["result"]["item"]["id"] != user_id
        empty_export = api_client.get(
            "/v2/me/export", params=params, headers=user_headers
        )
        assert empty_export.status_code == 200, empty_export.text[:500]
        assert empty_export.json()["result"]["policies"] == []
    finally:
        _delete_account(api_client, user_headers)


def test_live_unauthenticated_users_round_trip_and_upgrade(
    api_client,
    user_headers: dict[str, str],
) -> None:
    """Exercise signed-out saving, conversion, and merge at sign-in.

    Every run uses fresh browser UUIDs and starts and ends by deleting the
    test user's account, so it leaves nothing behind and can run repeatedly.
    """
    params = {"country_id": COUNTRY_ID}
    legacy_policy_id = _v1_id(api_client, "policy", {"data": {}}, "policy_id")
    converted_browser = _browser_headers()
    merged_browser = _browser_headers()
    signed_out_only_browser = _browser_headers()
    # The upgrade must convert, so no account may exist for the test user yet.
    _delete_account(api_client, user_headers)
    try:
        saved = _assert_signed_out_saving(
            api_client, converted_browser, legacy_policy_id
        )

        # A signed-out browser's work is invisible to the signed-in user...
        other_work = _save_policy(api_client, signed_out_only_browser, legacy_policy_id)
        assert other_work["id"] not in _policy_ids(api_client, user_headers)

        # ...until sign-in converts this browser's user in place. The bearer
        # GET above provisioned the account, so delete it again first.
        _delete_account(api_client, user_headers)
        converted = api_client.post(
            "/v2/me/upgrade",
            params=params,
            headers={**user_headers, **converted_browser},
        )
        assert converted.status_code == 200, converted.text[:500]
        converted_result = converted.json()["result"]
        assert converted_result["outcome"] == "converted"
        account_id = converted_result["item"]["id"]
        assert account_id == converted_browser[UNAUTHENTICATED_USER_HEADER]
        assert converted_result["item"]["user_type"] == "standard"
        assert _policy_ids(api_client, user_headers) == {saved["id"]}
        refused = api_client.get("/v2/me", params=params, headers=converted_browser)
        assert refused.status_code == 401, refused.text[:500]

        # A second browser's work merges into the existing account unchanged.
        merged_work = _save_policy(api_client, merged_browser, legacy_policy_id)
        merged = api_client.post(
            "/v2/me/upgrade",
            params=params,
            headers={**user_headers, **merged_browser},
        )
        assert merged.status_code == 200, merged.text[:500]
        assert merged.json()["result"]["outcome"] == "merged"
        assert merged.json()["result"]["item"]["id"] == account_id
        assert _policy_ids(api_client, user_headers) == {saved["id"], merged_work["id"]}
        gone = api_client.get("/v2/me", params=params, headers=merged_browser)
        assert gone.status_code == 404, gone.text[:500]

        repeated = api_client.post(
            "/v2/me/upgrade",
            params=params,
            headers={**user_headers, **merged_browser},
        )
        assert repeated.status_code == 200, repeated.text[:500]
        assert repeated.json()["result"]["outcome"] == "none"

        # A signed-out browser can delete its own work, and nothing else.
        _delete_account(api_client, signed_out_only_browser)
        assert _policy_ids(api_client, signed_out_only_browser) == set()
        assert _policy_ids(api_client, user_headers) == {saved["id"], merged_work["id"]}
    finally:
        _delete_account(api_client, signed_out_only_browser)
        _delete_account(api_client, merged_browser)
        _delete_account(api_client, user_headers)
