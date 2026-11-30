"""Many parameter values, as request items for the policy and dynamic routes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

# Policy 99494, the largest US or UK v1 policy, sets 42 parameters.
PARAMETERS_IN_LARGEST_V1_POLICY = 42


def dated_value_items(
    value_count: int, *, parameter_count: int = PARAMETERS_IN_LARGEST_V1_POLICY
) -> list[dict[str, object]]:
    """Return ``value_count`` request items spread over ``parameter_count`` parameters.

    Each parameter's values start on consecutive days, so no parameter and
    start date repeat. Every item has a numeric value and both dates. The
    dates are written with milliseconds (``2026-01-01T00:00:00.000Z``), four
    bytes longer than app v3 writes them (``2026-01-01T00:00:00Z``), so a body
    of these items is at least as large as app v3's request of that many
    numeric values.
    """
    parameter_ids = [str(uuid4()) for _ in range(parameter_count)]
    first_day = datetime(2026, 1, 1, tzinfo=UTC)
    items: list[dict[str, object]] = []
    for index in range(value_count):
        start = first_day + timedelta(days=index // parameter_count)
        end = start + timedelta(hours=23, minutes=59, seconds=59)
        items.append(
            {
                "parameter_id": parameter_ids[index % parameter_count],
                "value": 12_345.67 + index,
                "start_date": start.isoformat(timespec="milliseconds").replace(
                    "+00:00", "Z"
                ),
                "end_date": end.isoformat(timespec="milliseconds").replace(
                    "+00:00", "Z"
                ),
            }
        )
    return items
