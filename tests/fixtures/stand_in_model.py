"""Stand-ins for the parts of a country model a household calculation reads."""

from types import SimpleNamespace


def stand_in_variable(value_type=float, *, name="stand_in", definition_period="year"):
    """Return a variable with what the API reads of policyengine-core's Variable."""
    return SimpleNamespace(
        name=name,
        value_type=value_type,
        definition_period=definition_period,
        set_input=None,
        requires_computation_after=None,
    )
