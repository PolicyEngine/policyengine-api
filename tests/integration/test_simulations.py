from policyengine_api.runtime_cache.core import CacheNamespace
from policyengine_api.runtime_cache.fake import InMemoryCacheBackend
from policyengine_api.runtime_cache.household_calculations import (
    HouseholdCalculationCache,
)
from policyengine_api.services.household_calculation_service import (
    HouseholdCalculationOptions,
    HouseholdCalculationService,
)
from tests.fixtures.integration.simulations import (
    SMALL_AXES_COUNT,
    TEST_COUNTRY_ID,
    TEST_STATE,
    TEST_YEAR,
    create_base_household,
    create_household_with_axes,
    create_small_axes,
)


class TestSimsWithAxes:
    def test__given_any_number_of_axes__sim_returns_valid_arrays(self):
        """Calculate a household with small axes, which keeps the test fast."""
        base_household = create_base_household()
        small_axes_config = create_small_axes()
        household_with_axes = create_household_with_axes(
            base_household, small_axes_config
        )
        service = HouseholdCalculationService(
            cache=HouseholdCalculationCache(
                InMemoryCacheBackend(), CacheNamespace("test", "installed-us-axes")
            )
        )
        calculation = service.calculate_household(
            TEST_COUNTRY_ID,
            household_with_axes,
            {},
            options=HouseholdCalculationOptions(add_missing=True),
        )
        result = calculation.household

        # This variable does not function like others; it is a list of member
        # names and is not calculated.
        uncalculated_variables = ["members"]

        # Verify every variable value is expanded across the configured axis.
        for entity_type in result:
            if entity_type == "axes":
                continue
            for entity_id in result[entity_type]:
                for variable_name in result[entity_type][entity_id]:
                    if variable_name in uncalculated_variables:
                        continue
                    for period in result[entity_type][entity_id][variable_name]:
                        value = result[entity_type][entity_id][variable_name][period]
                        assert isinstance(value, list), (
                            f"Expected an array for {variable_name} on "
                            f"{entity_id} in {period}, got {type(value).__name__}"
                        )
                        assert len(value) == SMALL_AXES_COUNT, (
                            f"Expected {SMALL_AXES_COUNT} values for "
                            f"{variable_name}, got {len(value)}"
                        )

        assert result["people"]["you"]["age"][TEST_YEAR] == [40] * SMALL_AXES_COUNT
        pay = [20_000, 25_000, 30_000, 35_000, 40_000]
        assert result["people"]["you"]["employment_income"][TEST_YEAR] == pay
        # The US model moves pay to this input after the simulation is built.
        # Nobody entered it, so the answer has to read it back.
        moved_pay = result["people"]["you"]["employment_income_before_lsr"]
        assert moved_pay == {TEST_YEAR: pay}
        assert (
            result["households"]["household"]["state_name"][TEST_YEAR]
            == [TEST_STATE] * SMALL_AXES_COUNT
        )
