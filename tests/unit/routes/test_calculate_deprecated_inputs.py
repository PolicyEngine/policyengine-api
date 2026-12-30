from unittest.mock import patch

import pytest
from flask import Flask

from policyengine_api.extensions import cache
from policyengine_api.routes import household_routes
from policyengine_api.services.household_calculation_service import (
    CalculationResult,
    HouseholdCalculationService,
)
from tests.fixtures.spm import household_result_fields


class DummyCountry:
    def __init__(self):
        self.household = None
        self.policy = None
        self.metadata = {
            "variables": {
                "age": {"entity": "person"},
                "employment_income": {"entity": "person"},
                "snap": {"entity": "spm_unit"},
            },
            "entities": {
                "person": {
                    "plural": "people",
                    "roles": {},
                },
                "spm_unit": {
                    "plural": "spm_units",
                    "roles": {
                        "member": {
                            "plural": "members",
                        },
                    },
                },
            },
            "parameters": {
                "gov.irs.income.exemption.amount": {"type": "parameter"},
            },
        }

    def calculate(self, household, policy, **_kwargs):
        self.household = household
        self.policy = policy
        return CalculationResult(
            household={"household": household, "policy": policy},
            **household_result_fields(years=["2025"]),
        )


@pytest.fixture
def calculate_client(monkeypatch):
    country = DummyCountry()
    monkeypatch.setattr(
        household_routes,
        "household_calculation_service",
        HouseholdCalculationService(country_provider=lambda: {"us": country}),
    )

    app = Flask(__name__)
    app.config.update(TESTING=True, CACHE_TYPE="NullCache")
    cache.init_app(app)
    app.register_blueprint(household_routes.household_bp)
    return app.test_client(), country


def test__calculate__drops_deprecated_input_with_warning(calculate_client):
    client, country = calculate_client
    household = {
        "people": {
            "you": {
                "age": {"2025": 49},
                "medical_out_of_pocket_expenses": {"2025": 0},
            }
        }
    }

    response = client.post("/us/calculate", json={"household": household})

    assert response.status_code == 200
    payload = response.get_json()
    assert "medical_out_of_pocket_expenses" not in country.household["people"]["you"]
    assert country.household["people"]["you"]["age"] == {"2025": 49}
    assert payload["result"]["household"] == country.household
    assert any(
        "medical_out_of_pocket_expenses" in warning
        and "people/you" in warning
        and "deprecated" in warning.lower()
        for warning in payload["warnings"]
    )
    assert "medical_out_of_pocket_expenses" in household["people"]["you"]


def test__calculate__drops_deprecated_axis_with_warning(calculate_client):
    client, country = calculate_client
    household = {
        "people": {"you": {"age": {"2025": 49}}},
        "axes": [
            [
                {
                    "name": "medical_out_of_pocket_expenses",
                    "period": "2025",
                    "min": 0,
                    "max": 100,
                    "count": 2,
                },
                {
                    "name": "employment_income",
                    "period": "2025",
                    "min": 0,
                    "max": 100,
                    "count": 2,
                },
            ]
        ],
    }

    response = client.post("/us/calculate", json={"household": household})

    assert response.status_code == 200
    payload = response.get_json()
    assert country.household["axes"] == [
        [
            {
                "name": "employment_income",
                "period": "2025",
                "min": 0,
                "max": 100,
                "count": 2,
            }
        ]
    ]
    assert any(
        "medical_out_of_pocket_expenses" in warning and "axes[0][0].name" in warning
        for warning in payload["warnings"]
    )


def test__calculate__omits_warnings_without_deprecated_input(calculate_client):
    client, country = calculate_client
    household = {
        "people": {
            "you": {
                "age": {"2025": 49},
            }
        }
    }

    with patch.object(
        household_routes,
        "start_observability_id",
    ) as start_observability_id:
        response = client.post("/us/calculate", json={"household": household})

    assert response.status_code == 200
    payload = response.get_json()
    assert "warnings" not in payload
    assert country.household == household
    start_observability_id.assert_called_once_with()


def test__calculate__returns_400_for_unrecognized_household_variable(
    calculate_client,
):
    client, country = calculate_client
    household = {
        "people": {
            "you": {
                "age": {"2025": 49},
                "employmnt_income": {"2025": 1_000},
            }
        }
    }

    with patch.object(
        household_routes,
        "start_observability_id",
    ) as start_observability_id:
        response = client.post("/us/calculate", json={"household": household})

    assert response.status_code == 400
    payload = response.get_json()
    assert payload["status"] == "error"
    assert payload["result"] is None
    assert "employmnt_income" in payload["message"]
    assert payload["errors"] == [
        {
            "type": "household_variable",
            "name": "employmnt_income",
            "path": "household.people.you.employmnt_income",
            "message": (
                "Unrecognized household variable `employmnt_income` at "
                "`household.people.you.employmnt_income`."
            ),
        }
    ]
    assert country.household is None
    start_observability_id.assert_not_called()


def test__calculate__returns_400_for_variable_on_wrong_entity(calculate_client):
    client, country = calculate_client
    household = {
        "people": {
            "you": {
                "age": {"2025": 49},
                "snap": {"2025": None},
            }
        }
    }

    response = client.post("/us/calculate", json={"household": household})

    assert response.status_code == 400
    payload = response.get_json()
    assert payload["errors"][0]["type"] == "household_variable_wrong_entity"
    assert payload["errors"][0]["name"] == "snap"
    assert payload["errors"][0]["expected_entity_plural"] == "spm_units"
    assert payload["errors"][0]["actual_entity_plural"] == "people"
    assert country.household is None


def test__calculate__returns_400_for_unrecognized_axis_variable(calculate_client):
    client, country = calculate_client
    household = {
        "people": {"you": {"age": {"2025": 49}}},
        "axes": [[{"name": "employmnt_income", "min": 0, "max": 100, "count": 2}]],
    }

    response = client.post("/us/calculate", json={"household": household})

    assert response.status_code == 400
    payload = response.get_json()
    assert len(payload["errors"]) == 1
    assert payload["errors"][0]["type"] == "household_axis_variable"
    assert payload["errors"][0]["name"] == "employmnt_income"
    assert payload["errors"][0]["path"] == "household.axes[0][0].name"
    assert country.household is None


def test__calculate__returns_400_for_unrecognized_policy_parameter(
    calculate_client,
):
    client, country = calculate_client
    household = {"people": {"you": {"age": {"2025": 49}}}}
    policy = {"gov.irs.income.exemption.amunt": {"2025-01-01.2025-12-31": 100}}

    response = client.post(
        "/us/calculate",
        json={"household": household, "policy": policy},
    )

    assert response.status_code == 400
    payload = response.get_json()
    assert payload["errors"][0]["type"] == "policy_parameter"
    assert payload["errors"][0]["name"] == "gov.irs.income.exemption.amunt"
    assert country.household is None


def test__calculate__preserves_relationship_fields(calculate_client):
    client, country = calculate_client
    household = {
        "people": {"you": {"age": {"2025": 49}}},
        "spm_units": {
            "spm_unit": {
                "members": ["you"],
                "snap": {"2025": None},
            }
        },
    }

    response = client.post("/us/calculate", json={"household": household})

    assert response.status_code == 200
    assert country.household == household


def test__calculate_full__drops_deprecated_input_after_add_missing(monkeypatch):
    country = DummyCountry()
    monkeypatch.setattr(
        household_routes,
        "household_calculation_service",
        HouseholdCalculationService(country_provider=lambda: {"us": country}),
    )
    monkeypatch.setattr(
        "policyengine_api.services.household_calculation_service.add_yearly_variables",
        lambda household, _country_id, _countries=None: (
            {
                **household,
                "people": {
                    **household["people"],
                    "you": {
                        **household["people"]["you"],
                        "employment_income": {"2025": None},
                    },
                },
            },
            {},
        ),
    )

    app = Flask(__name__)
    app.config.update(TESTING=True, CACHE_TYPE="NullCache")
    cache.init_app(app)
    app.register_blueprint(household_routes.household_bp)
    client = app.test_client()
    household = {
        "people": {
            "you": {
                "age": {"2025": 49},
                "medical_out_of_pocket_expenses": {"2025": 0},
            }
        }
    }

    response = client.post("/us/calculate-full", json={"household": household})

    assert response.status_code == 200
    payload = response.get_json()
    assert "medical_out_of_pocket_expenses" not in country.household["people"]["you"]
    assert country.household["people"]["you"]["employment_income"] == {"2025": None}
    assert any(
        "medical_out_of_pocket_expenses" in warning and "deprecated" in warning.lower()
        for warning in payload["warnings"]
    )
