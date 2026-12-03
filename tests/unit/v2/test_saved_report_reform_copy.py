"""Saved reports keep no copy of their reform's changes (D1 · 5a).

Report pages read the report's policy and dynamic records, so a saved report
stores no copy of the reform's changes (``provisions``) and no read returns
one. App v3 builds from before D1 · 5 still send the copy, so a save or an
update takes it and discards it. Rows saved before keep their copies, which
nothing reads, until D1 · 10's revision drops the column.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
import sqlalchemy as sa

from policyengine_api.data.v2.models import UserReportAssociation
from policyengine_api.services.v2.user_accounts.database_session import (
    AccountDatabaseSession,
)
from policyengine_api.services.v2.user_accounts.services import V2AccountService
from policyengine_api.services.v2.user_reports.database_session import (
    UserReportDatabaseSession,
)
from policyengine_api.services.v2.user_reports.services import V2UserReportService
from policyengine_api.services.v2.user_reports.types import (
    UserReportCreateFields,
    UserReportUpdateInput,
)
from tests.unit.v2.saved_report_reform_copies import (
    store_reform_copy,
    stored_reform_copy,
)
from tests.unit.v2.user_service_support import (
    ALICE,
    V2Store,
    default_legacy_references,
    v2_store,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from uuid import UUID

    from sqlalchemy.sql.dml import Insert, Update

REFORM_COPY = [
    {
        "path": "gov.irs.credits.ctc.amount",
        "breadcrumb": "Child Tax Credit amount",
        "baseline_value": 2000,
        "value": 3000,
    }
]


@pytest.fixture
def store() -> Iterator[V2Store]:
    with v2_store() as selected:
        yield selected


def _reports(store: V2Store) -> V2UserReportService:
    return V2UserReportService(
        UserReportDatabaseSession(store.sessions), default_legacy_references()
    )


def _save_report(store: V2Store, **fields: object) -> UUID:
    return (
        _reports(store)
        .create_user_report(
            principal=ALICE,
            association_input=UserReportCreateFields.model_validate(
                {"country_id": "us", "legacy_report_id": 615, **fields}
            ),
        )
        .id
    )


def _saved_report_holding_a_copy(store: V2Store) -> UUID:
    """Save a report, then store a copy in its row, as saves before D1 · 5a did."""
    user_report_id = _save_report(store, name="CTC report")
    with store.sessions.begin() as session:
        store_reform_copy(session, user_report_id, REFORM_COPY)
    return user_report_id


def _stored_copy(store: V2Store, user_report_id: UUID) -> object:
    with store.sessions() as session:
        return stored_reform_copy(session, user_report_id)


def test_a_save_takes_the_copy_and_stores_none(store: V2Store) -> None:
    reports = _reports(store)

    saved = reports.create_user_report(
        principal=ALICE,
        association_input=UserReportCreateFields.model_validate(
            {"country_id": "us", "legacy_report_id": 615, "provisions": REFORM_COPY}
        ),
    )

    assert _stored_copy(store, saved.id) is None
    assert not hasattr(saved, "provisions")


@pytest.mark.parametrize(
    ("changes", "expected_name"),
    [
        ({"provisions": [{**REFORM_COPY[0], "value": 4000}]}, "CTC report"),
        ({"provisions": None}, "CTC report"),
        ({"provisions": [], "name": "Renamed"}, "Renamed"),
    ],
)
def test_an_update_takes_the_copy_and_leaves_the_stored_one(
    store: V2Store, changes: dict[str, object], expected_name: str
) -> None:
    user_report_id = _saved_report_holding_a_copy(store)

    updated = _reports(store).patch_user_report(
        principal=ALICE,
        country_id="us",
        association_id=user_report_id,
        association_input=UserReportUpdateInput.model_validate(changes),
    )

    assert updated.name == expected_name
    assert not hasattr(updated, "provisions")
    assert _stored_copy(store, user_report_id) == REFORM_COPY


def test_no_read_returns_a_stored_copy(store: V2Store) -> None:
    user_report_id = _saved_report_holding_a_copy(store)
    reports = _reports(store)
    accounts = V2AccountService(AccountDatabaseSession(store.sessions))

    reads = {
        "owner's read": reports.get_user_report(
            principal=ALICE, country_id="us", association_id=user_report_id
        ),
        "owner's list": reports.list_user_reports(
            principal=ALICE, country_id="us"
        ).items[0],
        "shared read": reports.get_shared_user_report(
            country_id="us", association_id=user_report_id
        ),
        "account export": accounts.export_account(
            principal=ALICE, country_id="us"
        ).reports[0],
    }

    assert {name: read.id for name, read in reads.items()} == dict.fromkeys(
        reads, user_report_id
    )
    assert [name for name, read in reads.items() if hasattr(read, "provisions")] == []
    assert _stored_copy(store, user_report_id) == REFORM_COPY


def _update_naming_the_copy(user_report_id: UUID, owner_id: UUID) -> Update:
    del owner_id
    return (
        sa.update(UserReportAssociation)
        .where(UserReportAssociation.id == user_report_id)
        .values(provisions=REFORM_COPY)
        .execution_options(synchronize_session=False)
    )


def _insert_naming_the_copy(user_report_id: UUID, owner_id: UUID) -> Insert:
    del user_report_id
    return sa.insert(UserReportAssociation).values(
        id=uuid4(),
        country_id="us",
        user_id=owner_id,
        legacy_report_id=615,
        provisions=REFORM_COPY,
    )


@pytest.mark.parametrize(
    "statement_naming_the_copy",
    [_update_naming_the_copy, _insert_naming_the_copy],
    ids=["update", "insert"],
)
def test_no_statement_through_the_model_writes_a_copy(
    store: V2Store, statement_naming_the_copy: Callable[[UUID, UUID], Update | Insert]
) -> None:
    """No update or insert through the model can name ``provisions``.

    Its mapper leaves the column out, so a statement naming it fails before it
    reaches the database, whatever its synchronization. Only the column-only
    test class reaches the copies that rows saved before still hold.
    """
    user_report_id = _save_report(store, name="CTC report")

    with store.sessions() as session:
        saved = session.get(UserReportAssociation, user_report_id)
        assert saved is not None
        owner_id = saved.user_id
        with pytest.raises(AttributeError):
            session.execute(statement_naming_the_copy(user_report_id, owner_id))
