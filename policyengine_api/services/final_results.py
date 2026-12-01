"""Detect changes to stored v1 results.

Simulation and report records are shared. Once a service has verified that a
complete result is final, a PATCH can only repeat the stored state, as when a
browser retries a completed save.
"""

import json
from collections.abc import Mapping


def changes_stored_result(record: object, values: Mapping[str, object]) -> bool:
    """Whether applying ``values`` would change any of those fields on ``record``.

    ``values`` holds decoded JSON, as stored, so a retry in either encoding of the
    same output is a repeat.
    """
    for field, value in values.items():
        stored = getattr(record, field)
        if stored != value:
            return True
        # Python equates JSON booleans with numbers, including inside containers.
        if field == "output" and json.dumps(stored, sort_keys=True) != json.dumps(
            value, sort_keys=True
        ):
            return True
    return False
