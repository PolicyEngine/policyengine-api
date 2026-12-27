"""Stored policies name current parameter paths, in both APIs' databases.

New policies and dynamics are stored under current paths by every create
route. ``scripts/rewrite_stored_policies.py paths`` moves the ones stored
before. API v2's tables are read and written as API v1's runtime role, as in
staging and production.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlmodel import col

from policyengine_api.data.v1_models import Policy as V1Policy
from policyengine_api.data.v2.models import (
    DynamicParameter,
    DynamicParameterValue,
    Parameter,
    ParameterValue,
)
from policyengine_api.utils import hash_object
from tests.integration.stored_policy_rewrite_support import (
    ADDITIONAL_RATE,
    FIRST_PERIOD,
    INCOME_ELASTICITY,
    MAIN_RATE,
    OLD_INCOME_ELASTICITY,
    OLD_MAIN_RATE,
    StoredCatalog,
    emptied_v1_sessions,
    uk_catalog_in,
    v1_policy_client,
    v2_client,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from sqlalchemy.orm import Session as OrmSession
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.conftest import ManagedV2Roles


@pytest.fixture
def uk_catalog(v2_owner_sessions: sessionmaker[Session]) -> Iterator[StoredCatalog]:
    yield from uk_catalog_in(v2_owner_sessions)


@pytest.fixture
def policy_sessions(
    v1_sessions: sessionmaker[OrmSession],
) -> Iterator[sessionmaker[OrmSession]]:
    yield from emptied_v1_sessions(v1_sessions)


@pytest.fixture
def runtime_sessions(
    managed_v2_roles: ManagedV2Roles,
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
) -> sessionmaker[Session]:
    """Open API v2 sessions as API v1's runtime role."""
    return v2_sessions_as_role(managed_v2_roles.runtime)


def _v2_content(
    catalog: StoredCatalog, values_by_name: dict[str, float]
) -> dict[str, object]:
    return {
        "country_id": "uk",
        "tax_benefit_model_id": str(catalog.model_id),
        "parameter_values": [
            {
                "parameter_id": str(catalog.parameter_ids[name]),
                "value": value,
                "start_date": "2026-01-01T00:00:00Z",
                "end_date": "2026-12-31T00:00:00Z",
            }
            for name, value in values_by_name.items()
        ],
    }


def _stored_by_v1(
    monkeypatch: pytest.MonkeyPatch,
    v1_sessions: sessionmaker[OrmSession],
    values_by_name: dict[str, float],
) -> dict[str, float]:
    """Create a policy with ``POST /uk/policy``, and return the stored row's values."""
    response = v1_policy_client(monkeypatch, v1_sessions).post(
        "/uk/policy",
        json={
            "data": {
                name: {FIRST_PERIOD: value} for name, value in values_by_name.items()
            }
        },
    )
    assert response.status_code == 201, response.text
    with v1_sessions() as session:
        policy = session.scalars(select(V1Policy)).one()
    assert policy.policy_hash == hash_object(policy.policy_json)
    return {name: periods[FIRST_PERIOD] for name, periods in policy.policy_json.items()}


def _stored_by_v2(
    v2_sessions: sessionmaker[Session],
    catalog: StoredCatalog,
    route: str,
    values_by_name: dict[str, float],
) -> dict[str, float]:
    """Create a policy or dynamic on API v2, and return the stored rows' values."""
    response = v2_client(v2_sessions).post(
        f"{route}?country_id=uk", json=_v2_content(catalog, values_by_name)
    )
    assert response.status_code == 201, response.text
    item = response.json()["result"]["item"]
    statement = (
        select(col(DynamicParameter.name), col(DynamicParameterValue.value_json))
        .join(
            DynamicParameterValue,
            col(DynamicParameterValue.dynamic_parameter_id) == col(DynamicParameter.id),
        )
        .where(col(DynamicParameterValue.dynamic_id) == UUID(item["id"]))
        if route == "/v2/dynamics"
        else select(col(Parameter.name), col(ParameterValue.value_json))
        .join(ParameterValue, col(ParameterValue.parameter_id) == col(Parameter.id))
        .where(col(ParameterValue.policy_id) == UUID(item["id"]))
    )
    with v2_sessions() as session:
        stored = dict(session.execute(statement).tuples().all())
    assert stored == {
        value["parameter_name"]: value["value"] for value in item["parameter_values"]
    }
    return stored


@pytest.mark.parametrize(
    ("route", "sent_values", "stored_values"),
    [
        (
            "/uk/policy",
            {OLD_MAIN_RATE: 0.1, ADDITIONAL_RATE: 0.03},
            {MAIN_RATE: 0.1, ADDITIONAL_RATE: 0.03},
        ),
        (
            "/v2/policies",
            {OLD_MAIN_RATE: 0.1, ADDITIONAL_RATE: 0.03},
            {MAIN_RATE: 0.1, ADDITIONAL_RATE: 0.03},
        ),
        (
            "/v2/dynamics",
            {OLD_INCOME_ELASTICITY: -0.05},
            {INCOME_ELASTICITY: -0.05},
        ),
    ],
    ids=["v1-policy", "v2-policy", "v2-dynamic"],
)
def test_created_policy_stores_current_paths(  # noqa: PLR0913  # both databases' fixtures, then the case
    monkeypatch: pytest.MonkeyPatch,
    policy_sessions: sessionmaker[OrmSession],
    runtime_sessions: sessionmaker[Session],
    uk_catalog: StoredCatalog,
    route: str,
    sent_values: dict[str, float],
    stored_values: dict[str, float],
) -> None:
    """A policy or dynamic sent under an old path is stored under the current one."""
    stored = (
        _stored_by_v1(monkeypatch, policy_sessions, sent_values)
        if route == "/uk/policy"
        else _stored_by_v2(runtime_sessions, uk_catalog, route, sent_values)
    )

    assert stored == stored_values
