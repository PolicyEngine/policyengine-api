import os

os.environ.setdefault("FLASK_DEBUG", "1")

import pytest
from sqlalchemy.exc import OperationalError

from policyengine_api.data import orm
from policyengine_api.data.orm import get_remote_database_config


def test_remote_database_config_requires_instance_connection_name(monkeypatch):
    monkeypatch.delenv("POLICYENGINE_DB_INSTANCE_CONNECTION_NAME", raising=False)

    with pytest.raises(KeyError, match="POLICYENGINE_DB_INSTANCE_CONNECTION_NAME"):
        get_remote_database_config()


def test_remote_database_config_defaults_non_target_settings(monkeypatch):
    monkeypatch.setenv(
        "POLICYENGINE_DB_INSTANCE_CONNECTION_NAME",
        "policyengine-api:us-central1:policyengine-api-data",
    )
    monkeypatch.delenv("POLICYENGINE_DB_USER", raising=False)
    monkeypatch.delenv("POLICYENGINE_DB_NAME", raising=False)

    assert get_remote_database_config() == {
        "instance_connection_name": (
            "policyengine-api:us-central1:policyengine-api-data"
        ),
        "db_user": "policyengine",
        "db_name": "policyengine",
    }


def test_remote_database_config_can_target_non_production_db(monkeypatch):
    monkeypatch.setenv(
        "POLICYENGINE_DB_INSTANCE_CONNECTION_NAME",
        "policyengine-api-staging:us-central1:policyengine-api-data-staging",
    )
    monkeypatch.setenv("POLICYENGINE_DB_USER", "policyengine_staging")
    monkeypatch.setenv("POLICYENGINE_DB_NAME", "policyengine_staging")

    assert get_remote_database_config() == {
        "instance_connection_name": (
            "policyengine-api-staging:us-central1:policyengine-api-data-staging"
        ),
        "db_user": "policyengine_staging",
        "db_name": "policyengine_staging",
    }


def test_remote_engine_errors_leave_out_the_values_sent(monkeypatch):
    monkeypatch.setenv("POLICYENGINE_DB_INSTANCE_CONNECTION_NAME", "project:region:db")
    monkeypatch.setenv("POLICYENGINE_DB_PASSWORD", "unused")
    monkeypatch.setattr(orm, "Connector", lambda **_options: object())
    monkeypatch.setattr(orm._cloud_sql_state, "connector", None)

    engine = orm._build_remote_engine()

    assert engine.hide_parameters is True
    error = OperationalError(
        "UPDATE t SET v=%(v)s",
        {"v": "sent value"},
        Exception("lost connection"),
        hide_parameters=engine.hide_parameters,
    )
    assert "sent value" not in str(error)
