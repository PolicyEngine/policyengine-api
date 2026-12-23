"""UK households that give a month-only variable for another period get a 400.

policyengine-uk (3.12.3 here) takes its Universal Credit reclaim variables for
one calendar month only, and raises ValueError for any other period while it
reads the situation. These tests send households through the calculation routes
with the real UK model.
"""

from __future__ import annotations

import pytest
from flask import Flask

from policyengine_api.country import COUNTRIES
from policyengine_api.extensions import cache
from policyengine_api.routes import household_routes
from policyengine_api.services.household_calculation_service import (
    HouseholdCalculationService,
)

CALCULATION_ROUTES = ("/uk/calculate", "/uk/calculate-full")
BENEFIT_UNIT = "your immediate family"


@pytest.fixture
def uk_client(monkeypatch):
    monkeypatch.setattr(
        household_routes,
        "household_calculation_service",
        HouseholdCalculationService(country_provider=lambda: {"uk": COUNTRIES["uk"]}),
    )
    app = Flask(__name__)
    app.config.update(TESTING=True, CACHE_TYPE="NullCache")
    cache.init_app(app)
    app.register_blueprint(household_routes.household_bp)
    return app.test_client()


def uk_household(**benefit_unit_values: object) -> dict:
    """Return a one-adult UK household with these values on its benefit unit."""
    return {
        "people": {"you": {"age": {"2026": 40}}},
        "benunits": {BENEFIT_UNIT: {"members": ["you"], **benefit_unit_values}},
        "households": {"your household": {"members": ["you"]}},
    }


@pytest.mark.parametrize("route", CALCULATION_ROUTES)
@pytest.mark.parametrize("value", [100, None])
def test_a_reclaim_value_for_a_year_gets_the_invalid_input_400(uk_client, route, value):
    response = uk_client.post(
        route,
        json={"household": uk_household(uc_reclaim_earnings={"2026": value})},
    )

    assert response.status_code == 400
    payload = response.get_json()
    assert [(error["type"], error["path"]) for error in payload["errors"]] == [
        (
            "household_period",
            f"household.benunits.{BENEFIT_UNIT}.uc_reclaim_earnings.2026",
        )
    ]


@pytest.mark.parametrize("route", CALCULATION_ROUTES)
def test_a_reclaim_axis_over_the_default_period_gets_the_invalid_input_400(
    uk_client, route
):
    household = {
        **uk_household(),
        "axes": [[{"name": "uc_reclaim_earnings", "min": 0, "max": 1_000, "count": 2}]],
    }

    response = uk_client.post(route, json={"household": household})

    assert response.status_code == 400
    payload = response.get_json()
    assert [(error["type"], error["path"]) for error in payload["errors"]] == [
        ("household_axis", "household.axes[0][0].period")
    ]


def test_a_reclaim_value_for_one_calendar_month_is_calculated(uk_client):
    response = uk_client.post(
        "/uk/calculate",
        json={"household": uk_household(uc_reclaim_earnings={"2026-01": 100})},
    )

    assert response.status_code == 200
    assert response.get_json()["status"] == "ok"
