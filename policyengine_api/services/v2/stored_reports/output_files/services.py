"""Read columns of the output files the simulation service's workers write.

Each economy simulation run has one Parquet file in Cloud Storage, with every
entity's table (``simulation_runs.output_uri``). The file never changes, and
``policyengine-simulation-output-files``, which the workers read it with too,
decodes it.
"""

from __future__ import annotations

import hashlib
import re
from functools import cache
from typing import TYPE_CHECKING, Any

from google.api_core.exceptions import NotFound
from policyengine_simulation_output_files import deserialize_simulation_frames

from policyengine_api.services.v2.stored_reports.output_files.types import (
    SimulationOutputColumnMissingError,
    SimulationOutputGoneError,
    SimulationOutputStorageError,
    SimulationOutputUnreadableError,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from google.cloud.storage import (  # type: ignore[import-untyped]  # google-cloud-storage ships no type information
        Client,
    )

    from policyengine_api.services.v2.stored_reports.output_files.types import (
        SimulationOutputFile,
    )

# The files that are kept: simulation-runs/<environment>/<country>/<run ID>/...
# in the output bucket. Runs before 2026-11-11 wrote elsewhere, to a bucket
# that deletes its files after 30 days and that API v1 can't read.
KEPT_OUTPUT_URI = re.compile(r"gs://[^/]+/simulation-runs/.+")
# How long a download may wait for the connection or for more of the file, and
# how long it may go on being tried again.
DOWNLOAD_TIMEOUT_SECONDS = 30.0
DOWNLOAD_RETRY_SECONDS = 30.0


@cache
def _storage_client() -> Client:
    """Return the process's Cloud Storage client, for the service's own account."""
    from google.cloud.storage import Client

    return Client()


def download_output_file(output_uri: str) -> bytes:
    """Return the contents of the output file at ``output_uri``.

    Raise SimulationOutputGoneError when it does not exist, and
    SimulationOutputStorageError for any other failure, including a refused
    permission.
    """
    from google.cloud.storage import Blob
    from google.cloud.storage.retry import (  # type: ignore[import-untyped]  # google-cloud-storage ships no type information
        DEFAULT_RETRY,
    )

    try:
        contents: bytes = Blob.from_uri(
            output_uri, client=_storage_client()
        ).download_as_bytes(
            timeout=DOWNLOAD_TIMEOUT_SECONDS,
            retry=DEFAULT_RETRY.with_timeout(DOWNLOAD_RETRY_SECONDS),
        )
    except NotFound as error:
        msg = "The run's simulation output no longer exists"
        raise SimulationOutputGoneError(msg) from error
    except Exception as error:
        msg = "A simulation output file could not be downloaded"
        raise SimulationOutputStorageError(msg) from error
    return contents


def _decodes(contents: bytes, *, entity: str, columns: Sequence[str]) -> bool:
    """Return whether the output file holds ``columns`` of the entity's table."""
    try:
        deserialize_simulation_frames(contents, entity=entity, columns=columns)
    except (TypeError, ValueError):
        return False
    return True


def read_simulation_output(
    output_file: SimulationOutputFile,
    *,
    entity: str,
    columns: Sequence[str],
    download: Callable[[str], bytes],
) -> dict[str, list[Any]]:
    """Return ``columns`` of the entity's table in the output file, as stored.

    Each column is a list in the file's row order. ``download`` returns the
    contents of the file at an address, as ``download_output_file`` does, and
    its errors are raised. Raise SimulationOutputGoneError, without a
    download, for a run whose file was not kept,
    SimulationOutputUnreadableError when the contents don't match their
    recorded SHA-256 or aren't in the layout's version, and
    SimulationOutputColumnMissingError for a column the entity lacks.
    """
    output_uri = output_file.output_uri
    if output_uri is None or KEPT_OUTPUT_URI.fullmatch(output_uri) is None:
        msg = "The run's simulation output was not kept"
        raise SimulationOutputGoneError(msg)
    contents = download(output_uri)
    if hashlib.sha256(contents).hexdigest() != output_file.output_sha256:
        msg = (
            f"simulation run {output_file.simulation_run_id}'s output file does not "
            "match its recorded SHA-256"
        )
        raise SimulationOutputUnreadableError(msg)
    try:
        table = deserialize_simulation_frames(contents, entity=entity, columns=columns)
    except (TypeError, ValueError) as error:
        # The decoder refuses a missing column as it refuses an unreadable
        # file, so each column is asked for alone once none is seen to decode.
        if _decodes(contents, entity=entity, columns=()):
            for column in columns:
                if not _decodes(contents, entity=entity, columns=(column,)):
                    raise SimulationOutputColumnMissingError(column) from error
        msg = (
            f"simulation run {output_file.simulation_run_id}'s output file cannot be "
            "decoded"
        )
        raise SimulationOutputUnreadableError(msg) from error
    return {column: table[entity][column].tolist() for column in columns}
