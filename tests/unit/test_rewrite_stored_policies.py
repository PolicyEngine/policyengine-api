"""How ``rewrite_stored_policies.py`` reads its arguments and opens its databases.

What it does to them is in tests/integration/test_rewrite_stored_policies.py.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

import pytest
from sqlalchemy.engine import make_url

from policyengine_api.constants import POLICYENGINE_VERSION
from policyengine_api.data import orm
from policyengine_api.data.v2 import database as v2_database
from policyengine_api.data.v2.settings import (
    PostgresConnectionSettings,
    SupabaseTargetSettings,
    V2DatabaseSettings,
)
from scripts import rewrite_stored_policies

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sqlalchemy.engine import URL

RUNTIME_URL = make_url("postgresql+psycopg://runtime@localhost/database")


@pytest.mark.parametrize(
    ("read_only", "expected_v2_sessions"),
    [(True, "read-only sessions"), (False, "sessions")],
)
def test_only_a_dry_run_opens_read_only_sessions(
    monkeypatch: pytest.MonkeyPatch, *, read_only: bool, expected_v2_sessions: str
) -> None:
    """It takes API v1's engine and API v2's runtime URL, as the service does."""
    monkeypatch.setenv(
        "POLICYENGINE_DB_INSTANCE_CONNECTION_NAME", "project:region:instance"
    )
    closed: list[str] = []

    def sessions_named(name: str) -> object:
        @contextmanager
        def open_sessions(url: URL) -> Iterator[str]:
            assert url == RUNTIME_URL
            yield name
            closed.append(name)

        return open_sessions

    monkeypatch.setattr(
        rewrite_stored_policies,
        "load_v2_runtime_database_settings",
        lambda: V2DatabaseSettings(
            connection=PostgresConnectionSettings(RUNTIME_URL),
            target=SupabaseTargetSettings(project_ref="ref", environment="staging"),
        ),
    )
    monkeypatch.setattr(orm, "get_v1_session_factory", lambda: "API v1 sessions")
    monkeypatch.setattr(orm, "close_v1_engines", lambda: closed.append("API v1"))
    monkeypatch.setattr(v2_database, "unpooled_v2_sessions", sessions_named("sessions"))
    monkeypatch.setattr(
        v2_database,
        "unpooled_v2_read_only_sessions",
        sessions_named("read-only sessions"),
    )

    with rewrite_stored_policies.databases_from_environment(
        read_only=read_only
    ) as databases:
        assert databases.v1_sessions == "API v1 sessions"
        assert databases.v2_sessions == expected_v2_sessions
        assert databases.running_policyengine_version == POLICYENGINE_VERSION
        assert databases.environment == "staging"
        assert databases.api_v1_instance == "project:region:instance"
        assert closed == []

    assert closed == [expected_v2_sessions, "API v1"]


@pytest.mark.parametrize(
    "arguments",
    [
        ["paths"],
        ["paths", "--dry-run", "--apply"],
        ["paths", "--dry-run", "--backup-file", "backup.jsonl"],
        ["paths", "--restore", "missing.jsonl"],
    ],
)
def test_bad_arguments_exit_before_anything_connects(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, arguments: list[str]
) -> None:
    monkeypatch.chdir(tmp_path)

    def refuse_to_connect(*, read_only: bool) -> object:
        pytest.fail(f"it connected with read_only={read_only}")

    with pytest.raises(SystemExit) as stopped:
        rewrite_stored_policies.main(arguments, databases_factory=refuse_to_connect)

    assert stopped.value.code == 2
    assert list(tmp_path.iterdir()) == []
