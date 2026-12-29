"""An old parameter name's ID becomes the current name's in the same catalog version."""

from __future__ import annotations

from uuid import UUID

import pytest

from policyengine_api.data.v2.models import Parameter
from policyengine_api.services.v2.policies.transformations import (
    current_names_of_old_parameters,
    with_current_parameter_ids,
)
from policyengine_api.services.v2.policies.types import ResolvedPolicyCreationInput
from policyengine_api.services.v2.policies.validators import (
    ParameterNamesConflictError,
    PolicyCatalogValidationError,
)

MODEL_ID = UUID("00000000-0000-0000-0000-000000000010")
MODEL_VERSION_ID = UUID("00000000-0000-0000-0000-000000000020")
OLD_ID = UUID("00000000-0000-0000-0000-000000000030")
CURRENT_ID = UUID("00000000-0000-0000-0000-000000000040")
OTHER_ID = UUID("00000000-0000-0000-0000-000000000050")
OLD_NAME = "gov.hmrc.national_insurance.class_4.rates.main"
CURRENT_NAME = "gov.hmrc.national_insurance.class_4.contribution_scale[1].rate"
NAMES = {OLD_ID: OLD_NAME, CURRENT_ID: CURRENT_NAME, OTHER_ID: "gov.hmrc.rate"}
CURRENT_PARAMETERS = {
    CURRENT_NAME: Parameter(
        id=CURRENT_ID, name=CURRENT_NAME, tax_benefit_model_version_id=MODEL_VERSION_ID
    )
}
# A parameter's ID, value, start year and end year (None for no end date).
ShortValue = tuple[UUID, object, int, int | None]


def _content(*values: ShortValue) -> ResolvedPolicyCreationInput:
    return ResolvedPolicyCreationInput.model_validate(
        {
            "country_id": "uk",
            "tax_benefit_model_id": MODEL_ID,
            "tax_benefit_model_version_id": MODEL_VERSION_ID,
            "policyengine_version": "6.25.2",
            "parameter_values": [
                {
                    "parameter_id": parameter_id,
                    "value": value,
                    "start_date": f"{start_year}-01-01T00:00:00Z",
                    "end_date": (
                        None if end_year is None else f"{end_year}-12-31T00:00:00Z"
                    ),
                }
                for parameter_id, value, start_year, end_year in values
            ],
        }
    )


def _short_values(content: ResolvedPolicyCreationInput) -> list[ShortValue]:
    return sorted(
        (
            value.parameter_id,
            value.value,
            value.start_date.year,
            None if value.end_date is None else value.end_date.year,
        )
        for value in content.parameter_values
    )


def _with_current_ids(
    content: ResolvedPolicyCreationInput,
    current_parameters: dict[str, Parameter] = CURRENT_PARAMETERS,
) -> ResolvedPolicyCreationInput:
    sent_ids = {value.parameter_id for value in content.parameter_values}
    return with_current_parameter_ids(
        content,
        parameter_names={sent_id: NAMES[sent_id] for sent_id in sent_ids},
        current_parameters=current_parameters,
    )


def test_only_parameters_given_under_an_old_name_have_a_current_name_to_read() -> None:
    assert current_names_of_old_parameters("uk", NAMES.values()) == {CURRENT_NAME}
    assert current_names_of_old_parameters("us", NAMES.values()) == set()


def test_both_ids_values_are_kept_under_the_current_id() -> None:
    content = _content(
        (OLD_ID, 0.06, 2026, 2026),
        (OLD_ID, 0.07, 2027, 2027),
        (CURRENT_ID, 0.08, 2028, None),
        (OTHER_ID, 0.2, 2026, None),
    )

    assert _short_values(_with_current_ids(content)) == [
        (CURRENT_ID, 0.06, 2026, 2026),
        (CURRENT_ID, 0.07, 2027, 2027),
        (CURRENT_ID, 0.08, 2028, None),
        (OTHER_ID, 0.2, 2026, None),
    ]


@pytest.mark.parametrize("longer_id", [OLD_ID, CURRENT_ID])
@pytest.mark.parametrize("later_end_year", [2030, None])
def test_equal_values_from_one_date_become_the_one_that_ends_later(
    longer_id: UUID, later_end_year: int | None
) -> None:
    shorter_id = CURRENT_ID if longer_id == OLD_ID else OLD_ID
    content = _content(
        (longer_id, 1, 2026, later_end_year), (shorter_id, 1.0, 2026, 2026)
    )

    assert _short_values(_with_current_ids(content)) == [
        (CURRENT_ID, 1, 2026, later_end_year)
    ]


@pytest.mark.parametrize(
    ("old_value", "current_value"),
    [
        ((OLD_ID, 0.06, 2026, 2026), (CURRENT_ID, 0.08, 2026, 2026)),
        ((OLD_ID, 0.06, 2026, None), (CURRENT_ID, 0.08, 2030, 2030)),
        ((OLD_ID, 0.06, 2030, 2030), (CURRENT_ID, 0.08, 2026, None)),
        ((OLD_ID, True, 2026, 2026), (CURRENT_ID, 1, 2026, 2026)),
        # Equal values. Under one ID, the one with no end date would stop where
        # the other starts, and current law would follow the other.
        ((OLD_ID, 0.06, 2026, None), (CURRENT_ID, 0.06, 2028, 2028)),
        ((OLD_ID, 0.06, 2028, 2028), (CURRENT_ID, 0.06, 2026, None)),
    ],
)
def test_different_values_for_a_shared_date_are_refused_naming_both_paths(
    old_value: ShortValue, current_value: ShortValue
) -> None:
    with pytest.raises(ParameterNamesConflictError) as raised:
        _with_current_ids(_content(old_value, current_value))

    assert raised.value.parameter_names == (OLD_NAME, CURRENT_NAME)
    assert OLD_NAME in str(raised.value)
    assert CURRENT_NAME in str(raised.value)
    # Both create routes answer 400 with the message of this error's base class.
    assert isinstance(raised.value, PolicyCatalogValidationError)


def test_a_version_without_the_current_name_keeps_the_old_id() -> None:
    content = _content((OLD_ID, 0.06, 2026, None))

    assert _with_current_ids(content, current_parameters={}) == content
