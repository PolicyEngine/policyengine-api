"""Runs of the command ``paths`` for the integration tests, and what they change.

``paths_runner`` runs it on both disposable databases. The rest reads what a run
changed, or does something else to the databases during or after one.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from functools import partial
from typing import TYPE_CHECKING, Any

from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError

from policyengine_api.data.v1_models import Policy as V1Policy
from policyengine_api.data.v2.models import LegacyPolicyMapping, UserPolicy
from scripts import rewrite_stored_policies
from scripts.stored_policy_paths import PolicyDatabases
from tests.fixtures.database_sessions import v2_role_sessions
from tests.integration.stored_old_path_rows import WITHOUT_A_COPY, add_v2_policy
from tests.integration.stored_policy_rewrite_support import (
    FIRST_PERIOD,
    MAIN_RATE,
    RUNNING_VERSION,
    StoredCatalog,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from uuid import UUID

    import pytest
    from sqlalchemy.orm import Session as OrmSession
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    CommandRun = tuple[int, dict[str, Any]]


def paths_runner(
    capsys: pytest.CaptureFixture[str],
    v1_sessions: sessionmaker[OrmSession],
    v2_database_url: str,
    v2_runtime_role: str,
) -> Callable[..., CommandRun]:
    """Return a function that runs the command ``paths`` as API v1's runtime role.

    It returns the exit code and the printed document. A dry run's API v2
    transactions are read only, as the command opens them.
    """

    @contextmanager
    def databases(
        version: str, api_v1_instance: str, *, read_only: bool
    ) -> Iterator[PolicyDatabases]:
        with v2_role_sessions(
            v2_database_url, v2_runtime_role, read_only=read_only
        ) as v2_sessions:
            yield PolicyDatabases(
                v1_sessions=v1_sessions,
                v2_sessions=v2_sessions,
                running_policyengine_version=version,
                environment="test",
                api_v1_instance=api_v1_instance,
            )

    def run(
        *arguments: str,
        version: str = RUNNING_VERSION,
        api_v1_instance: str = "test instance",
    ) -> CommandRun:
        exit_code = rewrite_stored_policies.main(
            ["paths", *arguments],
            databases_factory=partial(databases, version, api_v1_instance),
        )
        return exit_code, json.loads(capsys.readouterr().out)

    return run


def v1_policies(
    v1_sessions: sessionmaker[OrmSession],
) -> dict[int, tuple[dict[str, Any], str]]:
    """Return each API v1 policy's content and hash by its ID."""
    with v1_sessions() as session:
        return {
            policy.id: (policy.policy_json, policy.policy_hash)
            for policy in session.scalars(select(V1Policy))
        }


def copies_mapped(
    v2_sessions: sessionmaker[Session],
) -> dict[int, tuple[UUID, UUID | None, str]]:
    """Return each API v1 policy's copy and source hash by its ID."""
    with v2_sessions() as session:
        return {
            mapping.legacy_policy_id: (
                mapping.policy_id,
                mapping.dynamic_id,
                mapping.source_policy_hash,
            )
            for mapping in session.scalars(select(LegacyPolicyMapping))
        }


def saved_policy_ids(v2_sessions: sessionmaker[Session]) -> dict[UUID, UUID | None]:
    """Return the API v2 policy each saved policy names, by the saved policy's ID."""
    with v2_sessions() as session:
        return {
            saved.id: saved.policy_id for saved in session.scalars(select(UserPolicy))
        }


def save_policy(
    v2_sessions: sessionmaker[Session],
    policy_id: UUID,
    *,
    owned_as: UUID,
    legacy_policy_id: int | None = None,
) -> UUID:
    """Save an API v2 policy for the owner of another saved policy."""
    with v2_sessions.begin() as session:
        saved = UserPolicy(
            user_id=session.get_one(UserPolicy, owned_as).user_id,
            policy_id=policy_id,
            legacy_policy_id=legacy_policy_id,
            country_id="uk",
            name="Saved meanwhile",
        )
        session.add(saved)
        session.flush()
        return saved.id


@contextmanager
def refused_updates(
    model: type[Any], refuses: Callable[[Any], bool] = lambda _row: True
) -> Iterator[None]:
    """Make the database refuse the updates of these rows, once they are sent."""

    def refuse(_mapper: object, _connection: object, row: object) -> None:
        if refuses(row):
            statement = f"UPDATE {model.__tablename__}"
            raise OperationalError(statement, None, Exception(statement))

    event.listen(model, "after_update", refuse)
    try:
        yield
    finally:
        event.remove(model, "after_update", refuse)


def after_step(
    monkeypatch: pytest.MonkeyPatch, step_name: str, action: Callable[[], None]
) -> None:
    """Do something else to the databases right after a step of the run."""
    step = getattr(rewrite_stored_policies, step_name)

    def step_then_action(
        *arguments: Any,
    ) -> object:
        result = step(*arguments)
        action()
        return result

    monkeypatch.setattr(rewrite_stored_policies, step_name, step_then_action)


@contextmanager
def once_during_the_copies(action: Callable[[], None]) -> Iterator[None]:
    """Do something else to the databases while a run makes its first new copy.

    It happens as the run moves the first saved policy, inside the transaction
    that makes the copy.
    """
    done = False

    def act(_mapper: object, _connection: object, _saved: UserPolicy) -> None:
        nonlocal done
        if not done:
            done = True
            action()

    event.listen(UserPolicy, "after_update", act)
    try:
        yield
    finally:
        event.remove(UserPolicy, "after_update", act)
    assert done


def add_first_copy(
    v2_owner_sessions: sessionmaker[Session],
    catalog: StoredCatalog,
    source_policy_hash: str,
) -> None:
    """Copy WITHOUT_A_COPY to API v2 as the create route does now."""
    with v2_owner_sessions.begin() as session:
        session.add(
            LegacyPolicyMapping(
                country_id="uk",
                legacy_policy_id=WITHOUT_A_COPY,
                policy_id=add_v2_policy(
                    session, catalog, {MAIN_RATE: {FIRST_PERIOD: 0.2}}
                ),
                source_policy_hash=source_policy_hash,
            )
        )
