"""Service tests for v2 user-household associations."""

from __future__ import annotations

from uuid import UUID

import pytest
from sqlmodel import select

from policyengine_api.data.v2.models import Household, UserHouseholdAssociation
from policyengine_api.services.v2.user_households.database_session import (
    UserHouseholdDatabaseSession,
)
from policyengine_api.services.v2.user_households.services import (
    V2UserHouseholdService,
)
from policyengine_api.services.v2.user_households.types import (
    UserHouseholdCreateFields,
    UserHouseholdRead,
    UserHouseholdUpdateInput,
)
from policyengine_api.services.v2.user_households.validators import (
    AssociationCountryConflictError,
    AssociationHouseholdNotFoundError,
    UserHouseholdNotFoundError,
)
from tests.unit.v2.user_route_support import user_route_client
from tests.unit.v2.user_service_support import (
    ALICE,
    BOB,
    MAPPED_LEGACY_HOUSEHOLD_ID,
    V2Store,
    store_v1_household_number,
    v2_store,
)

UNKNOWN_HOUSEHOLD_ID = UUID("00000000-0000-0000-0000-000000000099")
UNCOPIED_LEGACY_HOUSEHOLD_ID = 10


@pytest.fixture
def store():
    with v2_store() as selected:
        yield (
            V2UserHouseholdService(UserHouseholdDatabaseSession(selected.sessions)),
            selected,
        )


def _other_us_household(selected: V2Store) -> UUID:
    """Store a second US household, which no v1 household was copied to."""
    with selected.sessions.begin() as session:
        household = Household(
            country_id="us",
            default_year=2026,
            household_data={"people": [], "household": []},
            canonicalization_version=1,
            content_hash="e" * 64,
        )
        session.add(household)
        session.flush()
        return household.id


def _saved(
    service: V2UserHouseholdService, household_id: UUID, **changes
) -> UserHouseholdRead:
    return service.create_user_household(
        principal=ALICE,
        association_input=UserHouseholdCreateFields(
            country_id="us", household_id=household_id, **changes
        ),
    )


def _saved_with_v1_number(
    service: V2UserHouseholdService, selected: V2Store, *, copied: bool
) -> UserHouseholdRead:
    """Return a row saved with a v1 number, and with its v2 copy if ``copied``."""
    saved = _saved(service, selected.household_id, name="Family", description="Note")
    store_v1_household_number(
        selected.sessions,
        saved.id,
        legacy_household_id=(
            MAPPED_LEGACY_HOUSEHOLD_ID if copied else UNCOPIED_LEGACY_HOUSEHOLD_ID
        ),
        household_id=selected.household_id if copied else None,
    )
    return service.get_user_household(
        principal=ALICE, country_id="us", association_id=saved.id
    )


def test_a_household_is_saved_by_its_v2_id(store) -> None:
    service, selected = store

    saved = _saved(service, selected.household_id, name="Family")

    assert (saved.household_id, saved.legacy_household_id, saved.name) == (
        selected.household_id,
        None,
        "Family",
    )


def test_a_missing_or_foreign_household_is_not_saved(store) -> None:
    service, selected = store

    for error, household_id in (
        (AssociationHouseholdNotFoundError, UNKNOWN_HOUSEHOLD_ID),
        (AssociationCountryConflictError, selected.uk_household_id),
    ):
        with pytest.raises(error):
            _saved(service, household_id)

    assert service.list_user_households(principal=ALICE, country_id="us").items == ()


def test_ownership_and_deletion(store) -> None:
    service, selected = store
    created = _saved(service, selected.household_id, name="Family")

    with pytest.raises(UserHouseholdNotFoundError):
        service.get_user_household(
            principal=BOB, country_id="us", association_id=created.id
        )
    with pytest.raises(UserHouseholdNotFoundError):
        service.delete_user_household(
            principal=BOB, country_id="us", association_id=created.id
        )
    with pytest.raises(UserHouseholdNotFoundError):
        service.patch_user_household(
            principal=BOB,
            country_id="us",
            association_id=created.id,
            association_input=UserHouseholdUpdateInput(
                household_id=selected.household_id
            ),
        )
    assert service.list_user_households(principal=BOB, country_id="us").items == ()

    service.delete_user_household(
        principal=ALICE, country_id="us", association_id=created.id
    )
    with selected.sessions() as session:
        assert session.exec(select(UserHouseholdAssociation)).all() == []
        assert session.get(Household, selected.household_id) is not None


@pytest.mark.parametrize("copied", [True, False])
def test_repointing_keeps_the_saved_row_and_clears_its_v1_number(
    store, *, copied: bool
) -> None:
    service, selected = store
    saved = _saved_with_v1_number(service, selected, copied=copied)
    other_household_id = _other_us_household(selected)

    repointed = service.patch_user_household(
        principal=ALICE,
        country_id="us",
        association_id=saved.id,
        association_input=UserHouseholdUpdateInput(household_id=other_household_id),
    )

    assert (repointed.household_id, repointed.legacy_household_id) == (
        other_household_id,
        None,
    )
    assert (repointed.id, repointed.name, repointed.description) == (
        saved.id,
        "Family",
        "Note",
    )
    assert repointed.created_at == saved.created_at
    assert repointed.updated_at >= saved.updated_at
    with selected.sessions() as session:
        stored = session.get(UserHouseholdAssociation, saved.id)
        assert stored is not None
        assert (stored.household_id, stored.legacy_household_id) == (
            other_household_id,
            None,
        )


@pytest.mark.parametrize("copied", [True, False])
def test_repointing_to_a_missing_or_foreign_household_changes_nothing(
    store, *, copied: bool
) -> None:
    service, selected = store
    saved = _saved_with_v1_number(service, selected, copied=copied)

    for error, household_id in (
        (AssociationHouseholdNotFoundError, UNKNOWN_HOUSEHOLD_ID),
        (AssociationCountryConflictError, selected.uk_household_id),
    ):
        with pytest.raises(error):
            service.patch_user_household(
                principal=ALICE,
                country_id="us",
                association_id=saved.id,
                association_input=UserHouseholdUpdateInput(
                    household_id=household_id, name="Lost"
                ),
            )

    assert (
        service.get_user_household(
            principal=ALICE, country_id="us", association_id=saved.id
        )
        == saved
    )


@pytest.mark.parametrize("copied", [True, False])
def test_a_row_with_a_v1_number_is_listed_opened_renamed_moved_and_deleted(
    store, *, copied: bool
) -> None:
    """Through the routes, as the app calls them."""
    service, selected = store
    saved = _saved_with_v1_number(service, selected, copied=copied)
    without_number = _saved(service, selected.household_id)
    client, _flask_calls = user_route_client(
        require_user=lambda: ALICE, v2_user_household_service_factory=lambda: service
    )
    collection = "/v2/user-households?country_id=us"
    detail = f"/v2/user-households/{saved.id}?country_id=us"

    everything = client.get(collection)
    by_number = client.get(
        f"{collection}&legacy_household_id={saved.legacy_household_id}"
    )
    opened = client.get(detail)
    renamed = client.patch(detail, json={"name": "Renamed"})

    assert [item["id"] for item in everything.json()["result"]["items"]] == [
        str(saved.id),
        str(without_number.id),
    ]
    [listed] = by_number.json()["result"]["items"]
    assert listed == opened.json()["result"]["item"]
    assert (listed["household_id"], listed["legacy_household_id"]) == (
        str(selected.household_id) if copied else None,
        saved.legacy_household_id,
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["result"]["item"] == {
        **listed,
        "name": "Renamed",
        "updated_at": renamed.json()["result"]["item"]["updated_at"],
    }

    other_household_id = _other_us_household(selected)
    moved = client.patch(detail, json={"household_id": str(other_household_id)})

    assert moved.status_code == 200, moved.text
    moved_item = moved.json()["result"]["item"]
    assert (
        moved_item["id"],
        moved_item["household_id"],
        moved_item["legacy_household_id"],
        moved_item["name"],
    ) == (str(saved.id), str(other_household_id), None, "Renamed")

    store_v1_household_number(
        selected.sessions,
        saved.id,
        legacy_household_id=UNCOPIED_LEGACY_HOUSEHOLD_ID,
        household_id=None,
    )
    deleted = client.delete(detail)

    assert deleted.status_code == 204, deleted.text
    assert client.get(detail).status_code == 404


def test_bob_lists_nothing_by_the_v1_number_of_alices_row(store) -> None:
    service, selected = store
    saved = _saved_with_v1_number(service, selected, copied=True)
    client, _flask_calls = user_route_client(
        require_user=lambda: BOB, v2_user_household_service_factory=lambda: service
    )

    listed = client.get(
        "/v2/user-households?country_id=us"
        f"&legacy_household_id={saved.legacy_household_id}"
    )

    assert listed.status_code == 200, listed.text
    assert listed.json()["result"]["items"] == []


@pytest.mark.parametrize("names_household_id", [False, True])
def test_a_body_with_a_v1_number_saves_and_changes_nothing(
    store, *, names_household_id: bool
) -> None:
    service, selected = store
    saved = _saved(service, selected.household_id, name="Family")
    client, _flask_calls = user_route_client(
        require_user=lambda: ALICE, v2_user_household_service_factory=lambda: service
    )
    body: dict[str, object] = {"legacy_household_id": MAPPED_LEGACY_HOUSEHOLD_ID}
    if names_household_id:
        body["household_id"] = str(selected.household_id)

    created = client.post(
        "/v2/user-households?country_id=us", json={"country_id": "us", **body}
    )
    patched = client.patch(
        f"/v2/user-households/{saved.id}?country_id=us", json={**body, "name": "Lost"}
    )

    for refused in (created, patched):
        assert refused.status_code == 422, refused.text
        assert refused.json() == {
            "status": "error",
            "message": "Invalid API v2 request",
        }
    page = service.list_user_households(principal=ALICE, country_id="us")
    assert page.items == (saved,)


def test_inputs_name_a_household_only_by_its_v2_id() -> None:
    household_id = str(UNKNOWN_HOUSEHOLD_ID)
    extra_number = r"legacy_household_id\n  Extra inputs are not permitted"

    for model, fields in (
        (UserHouseholdCreateFields, {"country_id": "us"}),
        (UserHouseholdUpdateInput, {}),
    ):
        named = model.model_validate({**fields, "household_id": household_id})
        assert named.household_id == UNKNOWN_HOUSEHOLD_ID
        for number in (1, None):
            for reference in ({}, {"household_id": household_id}):
                with pytest.raises(ValueError, match=extra_number):
                    model.model_validate(
                        {**fields, **reference, "legacy_household_id": number}
                    )
    with pytest.raises(ValueError, match=r"household_id\n  Field required"):
        UserHouseholdCreateFields.model_validate({"country_id": "us"})


def test_patch_input_rejects_reassignment_and_empty_changes() -> None:
    with pytest.raises(ValueError, match="At least one of household_id, name"):
        UserHouseholdUpdateInput()
    with pytest.raises(ValueError, match=r"user_id\n  Extra inputs are not permitted"):
        UserHouseholdUpdateInput.model_validate(
            {"user_id": "00000000-0000-0000-0000-0000000000a1"}
        )
    with pytest.raises(ValueError, match="household_id must not be null"):
        UserHouseholdUpdateInput(household_id=None)


def test_patch_input_accepts_a_v2_household_reference() -> None:
    repoint = UserHouseholdUpdateInput.model_validate(
        {"household_id": "00000000-0000-0000-0000-000000000001"}
    )

    assert repoint.household_id == UUID("00000000-0000-0000-0000-000000000001")
    assert repoint.model_fields_set == {"household_id"}
