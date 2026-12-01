"""Strict HTTP request models for v2 household calculations."""

from __future__ import annotations

from typing import Annotated, Literal, TypeVar

from pydantic import BaseModel, Discriminator, Tag

from policyengine_api.services.v2.household_calculations.types import (
    HouseholdCalculationInput,
    InlineHouseholdCalculationInput,
)

ServiceInputT = TypeVar("ServiceInputT", bound=BaseModel)
RequestForm = Literal["stored", "inline"]
STORED_FORM: RequestForm = "stored"
INLINE_FORM: RequestForm = "inline"


def _service_input(
    request: BaseModel, service_input_type: type[ServiceInputT]
) -> ServiceInputT:
    """Return the request as the calculation service's input, unset fields left out."""
    return service_input_type.model_validate(
        request.model_dump(mode="python", exclude_unset=True)
    )


class HouseholdCalculationRequest(HouseholdCalculationInput):
    """A stored household to calculate under a stored policy, or current law.

    ``household_id``, ``policy_id`` and ``dynamic_id`` name records of
    ``country_id`` stored through ``/v2/households``, ``/v2/policies`` and
    ``/v2/dynamics``; without ``policy_id`` the household is calculated under
    current law, and without ``dynamic_id`` with no model assumptions beyond
    the model's defaults, for the household's ``default_year``. Each group
    in ``axes`` varies its inputs together across ``count`` points; several
    groups form a grid of at most 10,000 points. ``add_missing_variables``
    adds every variable the household lacks before calculating.
    ``variables`` instead names the variables to calculate: each is added,
    empty, wherever the household gives it no value for that year, and
    calculated, and the household's own values are kept. It holds at most
    10,000 distinct names of 1 to 255 characters with no NUL character, each
    a variable of the running catalog version (unchecked when that version
    has no published catalog for the country), and is not given with
    ``add_missing_variables`` true; an empty list adds none. ``spm`` selects
    the SPM forecast scenario and geography for a US household. Each
    submission starts a new calculation.
    """

    def to_service_input(self) -> HouseholdCalculationInput:
        """Convert the request to the calculation service's input."""
        return _service_input(self, HouseholdCalculationInput)


class InlineHouseholdCalculationRequest(InlineHouseholdCalculationInput):
    """A household given in the request, to calculate for one year.

    ``household`` is the situation ``/calculate`` takes, without axes: its
    people and groups by plural (``people``, ``households``, ``tax_units``
    and so on), each record keyed by a name, with the groups' ``members``
    and one plain value per variable, such as ``"age": 40``, which is
    ``year``'s value; ``null`` asks for a value to be calculated. A variable
    may instead give values by month of ``year``, keyed ``YYYY-MM`` (such as
    ``{"2026-01": 4000}``), which are calculated as given; a value given by
    any other period is refused. ``policy`` gives each parameter's values by
    period, as ``/calculate``'s policy does; without it the household is
    calculated under current law. Each group in ``axes`` varies its inputs
    in ``year`` across ``count`` points; several groups form a grid of at
    most 10,000 points. ``add_missing_variables``, ``variables`` and ``spm``
    are as for a stored household. Neither the household nor the policy is stored, and
    the calculation is answered with no household or policy ID. Each
    submission starts a new calculation.
    """

    def to_service_input(self) -> InlineHouseholdCalculationInput:
        """Convert the request to the calculation service's input."""
        return _service_input(self, InlineHouseholdCalculationInput)


def _request_form(body: object) -> RequestForm | None:
    """Tell the two request forms apart by the household field the body names.

    A body naming ``household`` gives its household; any other names a
    stored one, and is refused as such without ``household_id``. A body
    naming both is in neither form.
    """
    if not isinstance(body, dict):
        return STORED_FORM
    if "household" not in body:
        return STORED_FORM
    if "household_id" in body:
        return None
    return INLINE_FORM


# The body of POST /v2/household-calculations: a stored household, or one
# given in the request.
HouseholdCalculationBody = Annotated[
    Annotated[HouseholdCalculationRequest, Tag(STORED_FORM)]
    | Annotated[InlineHouseholdCalculationRequest, Tag(INLINE_FORM)],
    Discriminator(_request_form),
]
