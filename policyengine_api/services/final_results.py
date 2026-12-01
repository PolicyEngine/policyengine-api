"""Detect changes to stored v1 results.

Simulation and report records are shared. Once a service has verified that a
complete result is final, a PATCH can only repeat the stored state, as when a
browser retries a completed save.
"""

from collections.abc import Mapping

from policyengine_api.runtime_cache.result_verification import result_digest


def changes_stored_result(record: object, values: Mapping[str, object]) -> bool:
    """Whether applying ``values`` would change any of those fields on ``record``.

    ``values`` holds decoded JSON, as stored, so a retry in either encoding of the
    same output is a repeat.
    """
    for field, value in values.items():
        stored = getattr(record, field)
        if field == "output":
            digest = result_digest(stored)
            if digest is None or digest != result_digest(value):
                return True
        elif stored != value:
            return True
    return False
