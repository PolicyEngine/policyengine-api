"""Saved reports keep the growth settings of their reform's indexed changes (D1 · 10).

App v3 lets a reform set a parameter from one year on and then grow it with an
index, such as CPI-U, rounded as the user chose. A policy keeps only the yearly
values that growth gives, so the saved report keeps the settings, in its
``provisions`` column, for Build to reopen the change as indexed.

It keeps them for indexed changes only (``growth`` set and not ``fixed``), under
the names app v3 has always sent: each item's ``path`` and ``growth`` keys,
without values, labels or dated schedules. Rows saved before D1 · 5 hold full
copies of the reform's changes, which every read returns as those settings too.
The column is a temporary home: project 17's back-end stage moves the settings
into policies and drops it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from policyengine_api.data.v2.models import UserReportAssociation
from policyengine_api.fastapi_routes.v2.user_reports.response_models import (
    UserReportItem,
)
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
from tests.unit.v2.user_service_support import (
    ALICE,
    V2Store,
    default_legacy_references,
    v2_store,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from uuid import UUID

# A value held fixed after the year it is set from.
FIXED_CHANGE = {
    "path": "gov.irs.credits.ctc.amount",
    "breadcrumb": "Child Tax Credit amount",
    "unit": "currency-USD",
    "baseline_value": 2000,
    "value": 3000,
    "growth": "fixed",
}
# A hand-set schedule of dated values, with no growth.
SCHEDULED_CHANGE = {
    "path": "gov.irs.credits.ctc.phase_out.rate",
    "breadcrumb": "CTC phase-out rate",
    "baseline_value": 0.05,
    "value": 0.04,
    "intervals": [
        {"start_date": "2026-01-01", "end_date": "2026-12-31", "value": 0.04}
    ],
}
# A value set from 2026 that grows with CPI-U from 2027, rounded down to $100.
INDEXED_CHANGE = {
    "path": "gov.irs.credits.ctc.refundable.individual_max",
    "breadcrumb": "Refundable CTC maximum",
    "unit": "currency-USD",
    "baseline_value": 1700,
    "value": 2000,
    "growth": "gov.bls.cpi.cpi_u",
    "growth_start": 2027,
    "growth_base": 2026,
    "growth_round_to": 100,
    "growth_round": "down",
}
INDEXED_SETTINGS = {
    "path": "gov.irs.credits.ctc.refundable.individual_max",
    "growth": "gov.bls.cpi.cpi_u",
    "growth_start": 2027,
    "growth_base": 2026,
    "growth_round_to": 100,
    "growth_round": "down",
}
# A value that grows as current law grows the parameter, with no rounding set.
CURRENT_LAW_CHANGE = {
    "path": "gov.irs.income.bracket.thresholds.1.single",
    "breadcrumb": "First bracket threshold, single",
    "unit": "currency-USD",
    "baseline_value": 11925,
    "value": 12000,
    "growth": "current_law",
    "growth_start": 2027,
}
CURRENT_LAW_SETTINGS = {
    "path": "gov.irs.income.bracket.thresholds.1.single",
    "growth": "current_law",
    "growth_start": 2027,
}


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


def _stored_settings(store: V2Store, user_report_id: UUID) -> object:
    with store.sessions() as session:
        saved = session.get(UserReportAssociation, user_report_id)
        assert saved is not None
        return saved.provisions


def _store_column(store: V2Store, user_report_id: UUID, stored: object) -> None:
    with store.sessions.begin() as session:
        saved = session.get(UserReportAssociation, user_report_id)
        assert saved is not None
        saved.provisions = stored


def test_a_save_keeps_only_the_settings_of_indexed_changes(store: V2Store) -> None:
    saved = _reports(store).create_user_report(
        principal=ALICE,
        association_input=UserReportCreateFields.model_validate(
            {
                "country_id": "us",
                "legacy_report_id": 615,
                "provisions": [
                    FIXED_CHANGE,
                    SCHEDULED_CHANGE,
                    INDEXED_CHANGE,
                    CURRENT_LAW_CHANGE,
                ],
            }
        ),
    )

    assert saved.provisions == [INDEXED_SETTINGS, CURRENT_LAW_SETTINGS]
    assert _stored_settings(store, saved.id) == [
        INDEXED_SETTINGS,
        CURRENT_LAW_SETTINGS,
    ]


def test_a_save_takes_settings_without_values_or_labels(store: V2Store) -> None:
    user_report_id = _save_report(
        store, provisions=[INDEXED_SETTINGS, CURRENT_LAW_SETTINGS]
    )

    assert _stored_settings(store, user_report_id) == [
        INDEXED_SETTINGS,
        CURRENT_LAW_SETTINGS,
    ]


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({}, None),
        ({"provisions": None}, None),
        ({"provisions": []}, []),
        ({"provisions": [FIXED_CHANGE, SCHEDULED_CHANGE]}, []),
    ],
    ids=["left-out", "null", "empty", "no-indexed-change"],
)
def test_a_save_with_no_indexed_change_keeps_no_settings(
    store: V2Store, fields: dict[str, object], expected: object
) -> None:
    user_report_id = _save_report(store, **fields)

    assert _stored_settings(store, user_report_id) == expected


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"provisions": [CURRENT_LAW_CHANGE]}, [CURRENT_LAW_SETTINGS]),
        ({"provisions": [FIXED_CHANGE]}, []),
        ({"provisions": None}, None),
        ({"name": "Renamed"}, [INDEXED_SETTINGS]),
    ],
    ids=["replaced", "no-indexed-change", "cleared", "left-out"],
)
def test_an_update_replaces_clears_or_keeps_the_settings(
    store: V2Store, changes: dict[str, object], expected: object
) -> None:
    user_report_id = _save_report(store, provisions=[INDEXED_CHANGE])

    updated = _reports(store).patch_user_report(
        principal=ALICE,
        country_id="us",
        association_id=user_report_id,
        association_input=UserReportUpdateInput.model_validate(changes),
    )

    assert updated.provisions == expected
    assert _stored_settings(store, user_report_id) == expected


def test_every_read_returns_the_settings_of_a_row_saved_before_d1_5(
    store: V2Store,
) -> None:
    """A row saved before D1 · 5 holds a full copy, which reads return as settings.

    Saves then stored each change as the request gave it, so a fixed change
    may have no ``growth`` key or a null one, and a value may have null growth
    keys. Reads leave the row as it is.
    """
    full_copy = [
        {key: value for key, value in FIXED_CHANGE.items() if key != "growth"},
        {**SCHEDULED_CHANGE, "growth": None},
        {**INDEXED_CHANGE, "intervals": SCHEDULED_CHANGE["intervals"]},
        {**CURRENT_LAW_CHANGE, "growth_base": None, "growth_round": None},
    ]
    user_report_id = _save_report(store, name="CTC report")
    _store_column(store, user_report_id, full_copy)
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

    assert [
        name
        for name, read in reads.items()
        if read.provisions != [INDEXED_SETTINGS, CURRENT_LAW_SETTINGS]
    ] == []
    assert _stored_settings(store, user_report_id) == full_copy


def test_reads_skip_stored_items_that_are_not_indexed_changes(
    store: V2Store,
) -> None:
    user_report_id = _save_report(store, name="CTC report")
    _store_column(
        store,
        user_report_id,
        [
            "gov.irs.credits.ctc.amount",
            {"growth": "gov.bls.cpi.cpi_u"},
            {"path": 5, "growth": "gov.bls.cpi.cpi_u"},
            {"path": "gov.irs.credits.ctc.amount", "growth": ""},
            # Growth keys that don't hold their types: the response item
            # couldn't carry them.
            {**INDEXED_SETTINGS, "growth_round": 5},
            {**INDEXED_SETTINGS, "growth_start": 2027.5},
            {**INDEXED_SETTINGS, "growth_base": True},
            {**INDEXED_SETTINGS, "growth_round_to": "100"},
            {**INDEXED_SETTINGS, "growth_round_to": 10**400},
            {**INDEXED_CHANGE, "retired_key": True},
        ],
    )

    read = _reports(store).get_user_report(
        principal=ALICE, country_id="us", association_id=user_report_id
    )

    assert read.provisions == [INDEXED_SETTINGS]
    assert UserReportItem.from_read(read).model_dump(mode="json")["provisions"] == [
        INDEXED_SETTINGS
    ]


@pytest.mark.parametrize(
    "stored",
    [5, "gov.irs.credits.ctc.amount", CURRENT_LAW_SETTINGS],
    ids=["number", "string", "object"],
)
def test_reads_return_no_settings_from_a_column_holding_no_list(
    store: V2Store, stored: object
) -> None:
    user_report_id = _save_report(store, name="CTC report")
    _store_column(store, user_report_id, stored)

    read = _reports(store).get_user_report(
        principal=ALICE, country_id="us", association_id=user_report_id
    )

    assert read.provisions is None
    assert UserReportItem.from_read(read).provisions is None
