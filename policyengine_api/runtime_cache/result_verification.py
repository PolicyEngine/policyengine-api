"""Server-side evidence for results returned by stored-household calculations."""

import hashlib
import json
from dataclasses import dataclass

from policyengine_api.runtime_cache.core import (
    CacheBackend,
    CacheNamespace,
    RecoverableJSONCache,
)


def _normalize_numbers(value: object) -> object:
    # A browser can serialize an integral float as an integer, including -0.0.
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {key: _normalize_numbers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize_numbers(item) for item in value]
    return value


def result_digest(output: object) -> str | None:
    """Hash JSON with stable object ordering and browser-compatible numbers."""
    try:
        encoded = json.dumps(
            _normalize_numbers(output),
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    except (TypeError, ValueError, RecursionError):
        return None
    return hashlib.sha256(encoded).hexdigest()


def verified_result(output: object, verification: object) -> dict[str, str] | None:
    """Check that the recorded evidence still belongs to this exact output."""
    if not isinstance(verification, dict) or output is None:
        return None
    fields = ("digest", "model_version", "report_cache_version")
    if not all(isinstance(verification.get(field), str) for field in fields):
        return None
    if verification["digest"] != result_digest(output):
        return None
    return {field: verification[field] for field in fields}


@dataclass(frozen=True)
class HouseholdResultKey:
    """The saved inputs shared by a household calculation and its simulation."""

    country_id: str
    household_id: str
    policy_id: int

    def for_digest(self, digest: str, generation: str | None = None) -> dict:
        """Key the evidence for an output, with an optional producer generation."""
        return {
            "country_id": self.country_id,
            "household_id": self.household_id,
            "policy_id": self.policy_id,
            "digest": digest,
            "generation": generation,
        }


class HouseholdResultVerificationCache:
    """Short-lived evidence for a calculation until the browser saves its output."""

    def __init__(self, client: CacheBackend, namespace: CacheNamespace) -> None:
        """Use the shared backend so a different revision can verify the save."""
        self._cache = RecoverableJSONCache(
            client,
            namespace,
            family="household-result-verification",
            schema_version=1,
            ttl_seconds=86_400,
        )

    def record(
        self,
        key: HouseholdResultKey,
        output: dict,
        model_version: str,
        report_cache_version: str,
    ) -> None:
        """Record the output of a successful server calculation."""
        digest = result_digest(output)
        if digest is not None:
            evidence = {
                "digest": digest,
                "model_version": model_version,
                "report_cache_version": report_cache_version,
            }
            self._cache.set(key.for_digest(digest, report_cache_version), evidence)
            self._cache.set(key.for_digest(digest), evidence)

    def find(
        self, key: HouseholdResultKey, output: object, current_generation: str
    ) -> dict[str, str] | None:
        """Prefer evidence for this generation, then look for another producer."""
        digest = result_digest(output)
        if digest is None:
            return None
        current = self._cache.get(key.for_digest(digest, current_generation))
        return verified_result(output, current) or verified_result(
            output, self._cache.get(key.for_digest(digest))
        )
