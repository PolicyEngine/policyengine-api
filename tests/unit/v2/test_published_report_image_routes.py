"""Routes that upload and remove a published report's card image, and serve it.

The owner of a published report, when author or admin, uploads its card
image as the raw request body (PNG, JPEG or WebP, at most 1 MiB) and removes
it. Anyone reads the image, with its SHA-256 as its ETag and a five-minute
public cache lifetime, and headers that keep a browser from treating it as
anything but an image.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest

from policyengine_api.data.v2.models import UserType
from policyengine_api.migration_flags import infer_route_group
from policyengine_api.services.v2.published_reports.types import (
    PublishedImageFile,
    PublishedImageRead,
    PublishedImageSummary,
)
from policyengine_api.services.v2.published_reports.validators import (
    PublicationImageNotFoundError,
    PublicationNotFoundError,
    PublishedImageNotFoundError,
    PublishedImageTooLargeError,
    PublishedReportStorageError,
    UnsupportedPublishedImageError,
)
from policyengine_api.services.v2.user_reports.validators import (
    UserReportNotFoundError,
)
from policyengine_api.services.v2.user_types.validators import (
    UserTypeBelowMinimumError,
)
from tests.unit.v2.user_route_support import (
    PRINCIPAL,
    RecordingService,
    user_route_client,
)

USER_REPORT_ID = UUID("00000000-0000-0000-0000-000000000063")
IMAGE_PATH = f"/v2/user-reports/{USER_REPORT_ID}/publication/image"
PUBLIC_IMAGE_PATH = f"/v2/published-reports/{USER_REPORT_ID}/image"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
DIGEST = "a" * 64
UPDATED_AT = datetime(2026, 11, 30, 9, tzinfo=UTC)
ONE_MEBIBYTE = 1024 * 1024
AUTHOR_CHECK = (
    "require_minimum_user_type",
    {"principal": PRINCIPAL, "minimum": UserType.AUTHOR},
)


def _client(
    publications: RecordingService | None = None,
    user_types: RecordingService | None = None,
    **client_options: Any,
):
    publications = publications or RecordingService(
        PublishedImageRead(
            media_type="image/png",
            sha256=DIGEST,
            size_bytes=len(PNG_BYTES),
            updated_at=UPDATED_AT,
        )
    )
    user_types = user_types or RecordingService(UserType.AUTHOR)
    client, _flask_calls = user_route_client(
        v2_published_report_service_factory=lambda: publications,
        v2_user_type_service_factory=lambda: user_types,
        **client_options,
    )
    return client, publications, user_types


def _upload(client, content: bytes = PNG_BYTES, media_type: str = "image/png"):
    return client.put(
        f"{IMAGE_PATH}?country_id=us",
        content=content,
        headers={"Content-Type": media_type},
    )


def test_an_author_uploads_the_card_image_as_the_raw_body() -> None:
    client, publications, user_types = _client()

    response = _upload(client)

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "message": None,
        "result": {
            "item": {
                "media_type": "image/png",
                "sha256": DIGEST,
                "size_bytes": len(PNG_BYTES),
                "updated_at": "2026-11-30T09:00:00Z",
            }
        },
    }
    assert user_types.calls == [AUTHOR_CHECK]
    ((method, arguments),) = publications.calls
    assert method == "put_publication_image"
    assert arguments["principal"] == PRINCIPAL
    assert arguments["country_id"] == "us"
    assert arguments["user_report_id"] == USER_REPORT_ID
    assert arguments["image"].declared_media_type == "image/png"
    assert arguments["image"].data == PNG_BYTES


def test_an_author_removes_the_card_image() -> None:
    publications = RecordingService()
    client, _publications, user_types = _client(publications)

    response = client.delete(f"{IMAGE_PATH}?country_id=us")

    assert response.status_code == 204
    assert response.content == b""
    assert user_types.calls == [AUTHOR_CHECK]
    assert publications.calls == [
        (
            "remove_publication_image",
            {
                "principal": PRINCIPAL,
                "country_id": "us",
                "user_report_id": USER_REPORT_ID,
            },
        )
    ]


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_changing_the_card_image_needs_author_or_above(method: str) -> None:
    user_types = RecordingService()
    user_types.error = UserTypeBelowMinimumError("Only authors and admins may do this")
    client, publications, _user_types = _client(user_types=user_types)

    response = client.request(
        method,
        f"{IMAGE_PATH}?country_id=us",
        content=PNG_BYTES,
        headers={"Content-Type": "image/png"},
    )

    assert response.status_code == 403
    assert response.json()["message"] == "Only authors and admins may do this"
    assert publications.calls == []


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_changing_the_card_image_needs_a_credential(method: str) -> None:
    client, publications, user_types = _client(require_user=None)

    response = client.request(
        method,
        f"{IMAGE_PATH}?country_id=us",
        content=PNG_BYTES,
        headers={"Content-Type": "image/png"},
    )

    assert response.status_code == 401
    assert publications.calls == []
    assert user_types.calls == []


def test_an_upload_over_one_mebibyte_is_refused_before_the_service() -> None:
    client, publications, _user_types = _client()

    response = _upload(client, PNG_BYTES + b"\x00" * ONE_MEBIBYTE)

    assert response.status_code == 413
    assert publications.calls == []


def test_an_upload_of_exactly_one_mebibyte_reaches_the_service() -> None:
    client, publications, _user_types = _client()
    largest = PNG_BYTES + b"\x00" * (ONE_MEBIBYTE - len(PNG_BYTES))

    response = _upload(client, largest)

    assert response.status_code == 200
    assert publications.calls[0][1]["image"].data == largest


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (UnsupportedPublishedImageError("not a PNG, JPEG or WebP image"), 415),
        (PublishedImageTooLargeError("over 1 MiB"), 413),
        (UserReportNotFoundError("no saved report"), 404),
        (PublicationNotFoundError("not published"), 404),
        (PublicationImageNotFoundError("no card image"), 404),
    ],
)
def test_the_services_refusals_answer_their_status(
    error: Exception, status: int
) -> None:
    publications = RecordingService()
    publications.error = error
    client, _publications, _user_types = _client(publications)

    response = _upload(client)

    assert response.status_code == status
    assert response.json()["message"] == str(error)


@pytest.mark.parametrize(
    "query",
    ["", "?country_id=xx", "?country_id=us&country_id=uk", "?country_id=us&a=1"],
)
def test_the_owner_routes_check_their_query(query: str) -> None:
    client, publications, _user_types = _client()

    uploaded = client.put(
        f"{IMAGE_PATH}{query}",
        content=PNG_BYTES,
        headers={"Content-Type": "image/png"},
    )
    removed = client.delete(f"{IMAGE_PATH}{query}")

    assert (uploaded.status_code, removed.status_code) == (422, 422)
    assert publications.calls == []


def _public_client(publications: RecordingService):
    # The default authenticator fails closed: no credential is ever accepted.
    client, _publications, user_types = _client(publications, require_user=None)
    return client, user_types


def _stored_image() -> PublishedImageFile:
    return PublishedImageFile(media_type="image/png", sha256=DIGEST, data=PNG_BYTES)


def _stored_image_service(data: bytes = PNG_BYTES) -> RecordingService:
    """Answer the image's summary, then its bytes, as the service does."""

    def answer(method: str, _arguments: dict[str, Any]) -> object:
        if method == "get_published_report_image_summary":
            return PublishedImageSummary(media_type="image/png", sha256=DIGEST)
        return PublishedImageFile(media_type="image/png", sha256=DIGEST, data=data)

    return RecordingService(answer)


def test_anyone_reads_the_card_image_with_its_digest_as_its_etag() -> None:
    publications = _stored_image_service()
    client, user_types = _public_client(publications)

    response = client.get(f"{PUBLIC_IMAGE_PATH}?country_id=us")

    assert response.status_code == 200
    assert response.content == PNG_BYTES
    assert response.headers["content-type"] == "image/png"
    assert response.headers["etag"] == f'"{DIGEST}"'
    assert response.headers["cache-control"] == "public, max-age=300"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert "Origin" in response.headers["vary"]
    assert publications.calls == [
        (
            "get_published_report_image_summary",
            {"country_id": "us", "user_report_id": USER_REPORT_ID},
        ),
        (
            "get_published_report_image",
            {"country_id": "us", "user_report_id": USER_REPORT_ID},
        ),
    ]
    assert user_types.calls == []


@pytest.mark.parametrize(
    "if_none_match", [f'"{DIGEST}"', f'W/"{DIGEST}"', f'"{"b" * 64}", "{DIGEST}"', "*"]
)
def test_a_reader_holding_the_current_image_gets_not_modified(
    if_none_match: str,
) -> None:
    publications = _stored_image_service()
    client, _user_types = _public_client(publications)

    response = client.get(
        f"{PUBLIC_IMAGE_PATH}?country_id=us",
        headers={"If-None-Match": if_none_match},
    )

    assert response.status_code == 304
    assert response.content == b""
    assert response.headers["etag"] == f'"{DIGEST}"'
    assert response.headers["cache-control"] == "public, max-age=300"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert "Origin" in response.headers["vary"]
    # The image's bytes aren't read for a reader who holds them.
    assert [method for method, _arguments in publications.calls] == [
        "get_published_report_image_summary"
    ]


def test_a_reader_holding_a_replaced_image_gets_the_new_one() -> None:
    client, _user_types = _public_client(_stored_image_service())

    response = client.get(
        f"{PUBLIC_IMAGE_PATH}?country_id=us",
        headers={"If-None-Match": f'"{"b" * 64}"'},
    )

    assert response.status_code == 200
    assert response.content == PNG_BYTES


def test_an_image_is_sent_uncompressed_to_a_reader_accepting_gzip() -> None:
    """PNG, JPEG and WebP are compressed already, so gzip would only cost time."""
    larger_than_the_gzip_minimum = PNG_BYTES + b"\x00" * 4096
    client, _user_types = _public_client(
        _stored_image_service(larger_than_the_gzip_minimum)
    )

    response = client.get(
        f"{PUBLIC_IMAGE_PATH}?country_id=us", headers={"Accept-Encoding": "gzip"}
    )

    assert response.status_code == 200
    assert "content-encoding" not in response.headers
    assert response.content == larger_than_the_gzip_minimum


def test_other_responses_are_still_compressed_for_a_reader_accepting_gzip() -> None:
    client, _user_types = _public_client(_stored_image_service())

    response = client.get("/v2/openapi.json", headers={"Accept-Encoding": "gzip"})

    assert response.status_code == 200
    assert response.headers["content-encoding"] == "gzip"


def test_the_size_limit_is_checked_before_the_author_check() -> None:
    """As on the other publication routes, a body over the limit is refused first."""
    user_types = RecordingService()
    user_types.error = UserTypeBelowMinimumError("Only authors and admins may do this")
    client, publications, _user_types = _client(user_types=user_types)

    response = _upload(client, PNG_BYTES + b"\x00" * ONE_MEBIBYTE)

    assert response.status_code == 413
    assert user_types.calls == []
    assert publications.calls == []


@pytest.mark.parametrize(
    ("error", "status", "message"),
    [
        (PublishedImageNotFoundError("no card image"), 404, "no card image"),
        (
            PublishedReportStorageError("down"),
            503,
            "V2 report storage is unavailable",
        ),
    ],
)
def test_the_public_image_reads_failures_answer_their_status(
    error: Exception, status: int, message: str
) -> None:
    publications = RecordingService()
    publications.error = error
    client, _user_types = _public_client(publications)

    response = client.get(f"{PUBLIC_IMAGE_PATH}?country_id=us")

    assert response.status_code == status
    assert response.json()["message"] == message


@pytest.mark.parametrize(
    "path",
    [
        PUBLIC_IMAGE_PATH,
        f"{PUBLIC_IMAGE_PATH}?country_id=xx",
        f"{PUBLIC_IMAGE_PATH}?country_id=us&sha256={DIGEST}",
        f"{PUBLIC_IMAGE_PATH}?country_id=us&country_id=uk",
        "/v2/published-reports/615/image?country_id=us",
    ],
)
def test_the_public_image_read_checks_its_query_and_id(path: str) -> None:
    publications = RecordingService(_stored_image())
    client, _user_types = _public_client(publications)

    response = client.get(path)

    assert response.status_code == 422
    assert publications.calls == []


def test_card_images_are_logged_with_reports() -> None:
    assert infer_route_group(IMAGE_PATH) == "report"
    assert infer_route_group(PUBLIC_IMAGE_PATH) == "report"


def test_openapi_documents_the_image_routes() -> None:
    client, _publications, _user_types = _client()

    paths = client.get("/v2/openapi.json").json()["paths"]

    owner = paths["/v2/user-reports/{association_id}/publication/image"]
    assert set(owner) == {"put", "delete"}
    assert set(owner["put"]["requestBody"]["content"]) == {
        "image/png",
        "image/jpeg",
        "image/webp",
    }
    assert set(owner["put"]["responses"]) >= {
        "200",
        "401",
        "403",
        "404",
        "413",
        "415",
        "422",
    }
    assert set(owner["delete"]["responses"]) >= {"204", "401", "403", "404", "413"}
    public = paths["/v2/published-reports/{user_report_id}/image"]["get"]
    assert "security" not in public
    assert set(public["responses"]) >= {"200", "304", "404", "422", "503"}
    assert set(public["responses"]["200"]["content"]) == {
        "image/png",
        "image/jpeg",
        "image/webp",
    }
    for status in ("200", "304"):
        assert set(public["responses"][status]["headers"]) == {
            "ETag",
            "Cache-Control",
            "Vary",
            "X-Content-Type-Options",
            "Content-Security-Policy",
        }
    assert [parameter["name"] for parameter in public["parameters"]] == [
        "user_report_id",
        "country_id",
    ]
