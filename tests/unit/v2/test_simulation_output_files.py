"""Read columns of a simulation run's output file, and download the file.

A stand-in bucket holds files in the workers' layout. The download itself is
tested with the Cloud Storage client against a local HTTP server.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.auth.exceptions import DefaultCredentialsError
from google.cloud import storage

from policyengine_api.services.v2.stored_reports.output_files import (
    services as output_files,
)
from policyengine_api.services.v2.stored_reports.output_files.types import (
    SimulationOutputColumnMissingError,
    SimulationOutputFile,
    SimulationOutputGoneError,
    SimulationOutputStorageError,
    SimulationOutputUnreadableError,
)
from tests.unit.v2.simulation_output_support import (
    BUCKET,
    LAYOUT,
    FakeBucket,
    household_table,
    output_file_bytes,
    simulation_output,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

OUTPUT_URI = f"{BUCKET}/simulation-runs/staging/us/a-run/output-abc.parquet"


def read_households(
    bucket: FakeBucket, output_file: SimulationOutputFile, *columns: str
) -> dict[str, list[object]]:
    return output_files.read_simulation_output(
        output_file, entity="household", columns=columns, download=bucket.download
    )


def test_a_read_gives_the_asked_columns_of_the_asked_entity_as_stored() -> None:
    bucket = FakeBucket()
    households = household_table()
    output_file = bucket.store(simulation_output(households))

    read = read_households(bucket, output_file, "household_id", "household_net_income")

    assert read == {
        "household_id": [1, 2, 3, 4, 5, 6],
        "household_net_income": [
            float(net_income) for net_income in households["household_net_income"]
        ],
    }
    assert bucket.downloads == [output_file.output_uri]


def test_a_column_the_entity_lacks_is_named() -> None:
    # "age" is a column of the file, but of its people.
    bucket = FakeBucket()
    output_file = bucket.store(simulation_output(household_table()))

    with pytest.raises(SimulationOutputColumnMissingError, match="'age'") as missing:
        read_households(bucket, output_file, "household_id", "age")

    assert missing.value.column == "age"


def test_a_file_of_another_format_version_is_unreadable() -> None:
    bucket = FakeBucket()
    output_file = bucket.store(
        output_file_bytes(
            {"household": household_table()},
            schema_version=LAYOUT.payload_schema_version + 1,
        )
    )

    with pytest.raises(SimulationOutputUnreadableError):
        read_households(bucket, output_file, "household_id")


def test_a_file_that_is_not_an_output_file_is_unreadable() -> None:
    bucket = FakeBucket()
    output_file = bucket.store(b"not a Parquet file")

    with pytest.raises(SimulationOutputUnreadableError):
        read_households(bucket, output_file, "household_id")


def test_a_file_whose_contents_are_not_the_recorded_ones_is_unreadable() -> None:
    bucket = FakeBucket()
    output_file = bucket.store(simulation_output(household_table()))
    recorded = replace(output_file, output_sha256="0" * 64)

    with pytest.raises(SimulationOutputUnreadableError, match="SHA-256"):
        read_households(bucket, recorded, "household_id")


@pytest.mark.parametrize(
    ("output_uri", "output_sha256"),
    [
        pytest.param(None, None, id="no file recorded"),
        pytest.param(
            "gs://run-artifacts/stage-12-runs/staging/2026/11/an-evaluation"
            "/simulations/baseline.parquet",
            "0" * 64,
            id="a file kept for 30 days",
        ),
    ],
)
def test_a_run_whose_file_was_not_kept_is_gone_without_a_download(
    output_uri: str | None, output_sha256: str | None
) -> None:
    bucket = FakeBucket()
    output_file = SimulationOutputFile(
        simulation_run_id=uuid4(), output_uri=output_uri, output_sha256=output_sha256
    )

    with pytest.raises(SimulationOutputGoneError):
        read_households(bucket, output_file, "household_id")

    assert bucket.downloads == []


@contextmanager
def storage_server(
    response_status: int, contents: bytes, *, unavailable_downloads: int = 0
) -> Iterator[list[str]]:
    """Serve every Cloud Storage request with one answer, listing their paths.

    The first ``unavailable_downloads`` downloads are answered 503 instead.
    ``output_files``'s client is the caller's to point here: the first item of
    the list is the server's address.
    """
    requests: list[str] = []

    class Answer(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append(self.path)
            unavailable = 0 < len(downloads_in(requests)) <= unavailable_downloads
            self.send_response(503 if unavailable else response_status)
            self.send_header("Content-Length", str(len(contents)))
            self.end_headers()
            self.wfile.write(contents)

        def log_message(self, *_arguments: object) -> None:
            """Print nothing."""

    server = HTTPServer(("127.0.0.1", 0), Answer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    requests.append(f"http://127.0.0.1:{server.server_port}")
    try:
        yield requests
    finally:
        server.shutdown()
        server.server_close()


def downloads_in(requests: list[str]) -> list[str]:
    """Return the downloads among the requests.

    The client also asks for the bucket's details, once, in the background.
    """
    return [request for request in requests if request.startswith("/download/")]


def use_storage_at(monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    client = storage.Client(
        project="a-project",
        credentials=AnonymousCredentials(),
        client_options={"api_endpoint": address},
    )
    monkeypatch.setattr(output_files, "_storage_client", lambda: client)


def test_a_download_returns_the_objects_contents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with storage_server(200, b"the file") as requests:
        use_storage_at(monkeypatch, requests[0])

        assert output_files.download_output_file(OUTPUT_URI) == b"the file"

    (path,) = downloads_in(requests)
    assert path.startswith(
        "/download/storage/v1/b/simulation-outputs/o/"
        "simulation-runs%2Fstaging%2Fus%2Fa-run%2Foutput-abc.parquet?"
    )


def test_a_download_storage_could_not_serve_at_first_is_tried_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with storage_server(200, b"the file", unavailable_downloads=1) as requests:
        use_storage_at(monkeypatch, requests[0])

        assert output_files.download_output_file(OUTPUT_URI) == b"the file"

    assert len(downloads_in(requests)) == 2


def test_a_download_is_tried_again_for_a_limited_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(output_files, "DOWNLOAD_RETRY_SECONDS", 0.1)
    with storage_server(503, b"Unavailable") as requests:
        use_storage_at(monkeypatch, requests[0])

        with pytest.raises(SimulationOutputStorageError):
            output_files.download_output_file(OUTPUT_URI)

    # The client's own limit, two minutes, allows many more.
    assert 1 <= len(downloads_in(requests)) <= 3


def test_a_download_of_an_object_that_does_not_exist_is_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with storage_server(404, b"No such object") as requests:
        use_storage_at(monkeypatch, requests[0])

        with pytest.raises(SimulationOutputGoneError):
            output_files.download_output_file(OUTPUT_URI)


def test_a_refused_download_is_a_storage_failure_not_a_gone_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A missing permission must not read as a run whose file was deleted.
    with storage_server(403, b"Permission denied") as requests:
        use_storage_at(monkeypatch, requests[0])

        with pytest.raises(SimulationOutputStorageError):
            output_files.download_output_file(OUTPUT_URI)


def test_a_download_without_credentials_is_a_storage_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_credentials() -> storage.Client:
        raise DefaultCredentialsError

    monkeypatch.setattr(output_files, "_storage_client", no_credentials)

    with pytest.raises(SimulationOutputStorageError):
        output_files.download_output_file(OUTPUT_URI)
