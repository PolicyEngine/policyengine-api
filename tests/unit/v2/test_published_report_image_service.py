"""Published reports' card images, on SQLite's copy of the schema.

The owner of a published report, an author or admin (the route checks the
type), uploads its card image: a PNG, JPEG or WebP of at most 1 MiB,
recognised by its first bytes, which must agree with the type the upload
declares. Uploading again replaces it, and the owner may remove it. The
owner's read and the public read name the image's type and SHA-256, and
anyone reads the image itself. The image is kept on the page's own row, so
withdrawing the page deletes it, and no other read of the page reads its
bytes.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import select
from sqlalchemy.exc import InvalidRequestError
from sqlmodel import col

from policyengine_api.data.v2.models import PublishedReport
from policyengine_api.services.v2.published_reports.database_connectors.reads import (
    lock_publication_row,
    read_publication_row,
    read_published_report_rows,
)
from policyengine_api.services.v2.published_reports.types import (
    PublicationCreateInput,
    PublicationUpdateInput,
    PublicationVersionInput,
    PublishedImageSummary,
    PublishedImageUpload,
)
from policyengine_api.services.v2.published_reports.validators import (
    PublicationImageNotFoundError,
    PublicationNotFoundError,
    PublishedImageNotFoundError,
    PublishedImageTooLargeError,
    UnsupportedPublishedImageError,
)
from policyengine_api.services.v2.user_reports.validators import (
    UserReportNotFoundError,
)
from tests.fixtures.database_sessions import recorded_statements, sqlite_v2_sessions
from tests.unit.v2.published_report_support import (
    author_principal,
    publication_body,
    published_report_service,
    store_report_run,
    store_saved_report,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from policyengine_api.services.v2.published_reports.services import (
        V2PublishedReportService,
    )
    from tests.unit.v2.published_report_support import SavedReportRows

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP_BYTES = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 64
ONE_MEBIBYTE = 1024 * 1024


@pytest.fixture
def sessions() -> Iterator[sessionmaker[Session]]:
    with sqlite_v2_sessions() as session_factory:
        yield session_factory


def _published(sessions: sessionmaker[Session]) -> SavedReportRows:
    """Store a saved report with a succeeded run, and publish it."""
    with sessions.begin() as session:
        saved = store_saved_report(session)
        assert saved.report_id is not None
        run_id = store_report_run(session, saved.report_id)
    published_report_service(sessions).publish_report(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
        publication_input=PublicationCreateInput.model_validate(
            publication_body(run_id)
        ),
    )
    return saved


def _upload(
    service: V2PublishedReportService,
    saved: SavedReportRows,
    data: bytes,
    declared_media_type: str | None = "image/png",
):
    return service.put_publication_image(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
        image=PublishedImageUpload(declared_media_type=declared_media_type, data=data),
    )


def _stored_images(
    sessions: sessionmaker[Session],
) -> list[tuple[str | None, str | None, bytes | None]]:
    """Return the three image columns of every page that has any of them set."""
    columns = (
        col(PublishedReport.image_media_type),
        col(PublishedReport.image_sha256),
        col(PublishedReport.image_data),
    )
    with sessions() as session:
        rows = session.execute(select(*columns)).all()
    return [(row[0], row[1], row[2]) for row in rows if any(row)]


def test_an_author_uploads_a_card_image_and_the_reads_name_it(sessions) -> None:
    saved = _published(sessions)
    service = published_report_service(sessions)
    before = service.get_publication(
        principal=saved.principal, country_id="us", user_report_id=saved.user_report_id
    )

    uploaded = _upload(service, saved, PNG_BYTES)

    digest = hashlib.sha256(PNG_BYTES).hexdigest()
    assert (uploaded.media_type, uploaded.sha256, uploaded.size_bytes) == (
        "image/png",
        digest,
        len(PNG_BYTES),
    )
    owner_read = service.get_publication(
        principal=saved.principal, country_id="us", user_report_id=saved.user_report_id
    )
    public_read = service.get_published_report(
        country_id="us", user_report_id=saved.user_report_id
    )
    expected = PublishedImageSummary(media_type="image/png", sha256=digest)
    assert before.image is None
    assert owner_read.image == expected
    assert public_read.image == expected
    # The image is one of the page's own fields, so it changes the page.
    assert owner_read.updated_at >= before.updated_at
    assert owner_read.updated_at == uploaded.updated_at


def test_uploading_again_replaces_the_card_image(sessions) -> None:
    saved = _published(sessions)
    service = published_report_service(sessions)

    _upload(service, saved, PNG_BYTES)
    replaced = _upload(service, saved, JPEG_BYTES, "image/jpeg")

    image = service.get_published_report_image(
        country_id="us", user_report_id=saved.user_report_id
    )
    assert replaced.media_type == "image/jpeg"
    assert (image.media_type, image.sha256, image.data) == (
        "image/jpeg",
        hashlib.sha256(JPEG_BYTES).hexdigest(),
        JPEG_BYTES,
    )
    assert _stored_images(sessions) == [("image/jpeg", image.sha256, JPEG_BYTES)]


def test_only_the_image_read_reads_the_images_bytes(sessions) -> None:
    saved = _published(sessions)
    service = published_report_service(sessions)
    _upload(service, saved, PNG_BYTES)
    with sessions.begin() as session:
        assert saved.report_id is not None
        newer_run_id = store_report_run(session, saved.report_id, days_later=1)
    page = {"country_id": "us", "user_report_id": saved.user_report_id}
    owned_page = {**page, "principal": saved.principal}

    with recorded_statements(sessions) as statements:
        service.get_publication(**owned_page)
        service.get_published_report(**page)
        service.get_published_report_image_summary(**page)
        service.list_published_reports(country_id="us", offset=0, limit=100)
        service.update_publication(
            **owned_page,
            publication_input=PublicationUpdateInput(summary="A shorter summary."),
        )
        service.add_publication_version(
            **owned_page, version_input=PublicationVersionInput(run_id=newer_run_id)
        )
        _upload(service, saved, JPEG_BYTES, "image/jpeg")
        service.remove_publication_image(**owned_page)
        _upload(service, saved, PNG_BYTES)
    with recorded_statements(sessions) as image_statements:
        service.get_published_report_image(**page)
    service.withdraw_publication(**owned_page)

    reads = [text for text in statements if text.lstrip().startswith("SELECT")]
    assert any("published_reports.content" in text for text in reads)
    assert not [text for text in reads if "image_data" in text]
    assert any("image_data" in text for text in image_statements)


@pytest.mark.parametrize("read", ["by its ID", "locked", "for anyone"])
def test_a_page_read_without_its_image_refuses_to_load_it(sessions, read: str) -> None:
    """Code that reads the bytes by mistake fails instead of reading up to 1 MiB."""
    saved = _published(sessions)
    _upload(published_report_service(sessions), saved, PNG_BYTES)

    with sessions() as session:
        if read == "by its ID":
            page = read_publication_row(session, user_report_id=saved.user_report_id)
        elif read == "locked":
            page = lock_publication_row(session, user_report_id=saved.user_report_id)
        else:
            rows = read_published_report_rows(
                session, country_id="us", user_report_id=saved.user_report_id
            )
            page = None if rows is None else rows[0]
        assert page is not None
        assert page.image_media_type == "image/png"
        with pytest.raises(InvalidRequestError, match="image_data"):
            _ = page.image_data


@pytest.mark.parametrize(
    ("data", "media_type"),
    [
        (PNG_BYTES, "image/png"),
        (JPEG_BYTES, "image/jpeg"),
        (WEBP_BYTES, "image/webp"),
    ],
)
def test_each_image_type_is_recognised_by_its_first_bytes(
    sessions, data: bytes, media_type: str
) -> None:
    saved = _published(sessions)

    uploaded = _upload(published_report_service(sessions), saved, data, media_type)

    assert uploaded.media_type == media_type


@pytest.mark.parametrize(
    "declared_media_type",
    ["IMAGE/PNG", "image/png; charset=binary", " image/png "],
)
def test_the_declared_type_is_read_without_case_or_parameters(
    sessions, declared_media_type: str
) -> None:
    saved = _published(sessions)

    uploaded = _upload(
        published_report_service(sessions), saved, PNG_BYTES, declared_media_type
    )

    assert uploaded.media_type == "image/png"


@pytest.mark.parametrize(
    ("data", "declared_media_type"),
    [
        (b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>', "image/png"),
        (b'<svg xmlns="http://www.w3.org/2000/svg"></svg>', "image/svg+xml"),
        (b"GIF89a" + b"\x00" * 32, "image/gif"),
        (b"GIF89a" + b"\x00" * 32, "image/png"),
        (b"", "image/png"),
        (b"\x89PNG\r\n", "image/png"),
        (b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 32, "image/webp"),
        (PNG_BYTES, "image/jpeg"),
        (JPEG_BYTES, "image/webp"),
        (PNG_BYTES, None),
        (PNG_BYTES, "application/octet-stream"),
        (PNG_BYTES, "image/svg+xml"),
    ],
)
def test_an_image_of_another_type_or_declared_as_another_is_refused(
    sessions, data: bytes, declared_media_type: str | None
) -> None:
    saved = _published(sessions)

    with pytest.raises(UnsupportedPublishedImageError):
        _upload(published_report_service(sessions), saved, data, declared_media_type)

    assert _stored_images(sessions) == []


def test_an_image_over_one_mebibyte_is_refused(sessions) -> None:
    saved = _published(sessions)
    service = published_report_service(sessions)
    largest = PNG_BYTES + b"\x00" * (ONE_MEBIBYTE - len(PNG_BYTES))

    with pytest.raises(PublishedImageTooLargeError):
        _upload(service, saved, largest + b"\x00")
    uploaded = _upload(service, saved, largest)

    assert uploaded.size_bytes == ONE_MEBIBYTE


def test_the_owner_removes_the_card_image(sessions) -> None:
    saved = _published(sessions)
    service = published_report_service(sessions)
    uploaded = _upload(service, saved, PNG_BYTES)

    service.remove_publication_image(
        principal=saved.principal, country_id="us", user_report_id=saved.user_report_id
    )

    owner_read = service.get_publication(
        principal=saved.principal, country_id="us", user_report_id=saved.user_report_id
    )
    assert owner_read.image is None
    assert owner_read.updated_at >= uploaded.updated_at
    assert _stored_images(sessions) == []
    with pytest.raises(PublishedImageNotFoundError):
        service.get_published_report_image(
            country_id="us", user_report_id=saved.user_report_id
        )
    with pytest.raises(PublicationImageNotFoundError):
        service.remove_publication_image(
            principal=saved.principal,
            country_id="us",
            user_report_id=saved.user_report_id,
        )


def test_removing_the_card_image_keeps_its_credit_and_where_it_shows(sessions) -> None:
    """The page shows the credit only while it has a picture, as a post does."""
    saved = _published(sessions)
    service = published_report_service(sessions)
    service.update_publication(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
        publication_input=PublicationUpdateInput.model_validate(
            {"image_credit": "Photo: Jane Doe", "hide_header_image": True}
        ),
    )
    _upload(service, saved, PNG_BYTES)

    service.remove_publication_image(
        principal=saved.principal, country_id="us", user_report_id=saved.user_report_id
    )

    owner_read = service.get_publication(
        principal=saved.principal, country_id="us", user_report_id=saved.user_report_id
    )
    assert owner_read.image is None
    assert owner_read.image_credit == "Photo: Jane Doe"
    assert owner_read.hide_header_image is True


def test_an_unpublished_or_unowned_saved_report_has_no_card_image_to_change(
    sessions,
) -> None:
    saved = _published(sessions)
    with sessions.begin() as session:
        unpublished = store_saved_report(session)
    service = published_report_service(sessions)
    stranger = author_principal()

    with pytest.raises(PublicationNotFoundError):
        _upload(service, unpublished, PNG_BYTES)
    with pytest.raises(PublicationNotFoundError):
        service.remove_publication_image(
            principal=unpublished.principal,
            country_id="us",
            user_report_id=unpublished.user_report_id,
        )
    with pytest.raises(UserReportNotFoundError):
        service.put_publication_image(
            principal=stranger,
            country_id="us",
            user_report_id=saved.user_report_id,
            image=PublishedImageUpload(declared_media_type="image/png", data=PNG_BYTES),
        )
    with pytest.raises(UserReportNotFoundError):
        service.remove_publication_image(
            principal=stranger, country_id="us", user_report_id=saved.user_report_id
        )
    with pytest.raises(UserReportNotFoundError):
        service.put_publication_image(
            principal=saved.principal,
            country_id="uk",
            user_report_id=saved.user_report_id,
            image=PublishedImageUpload(declared_media_type="image/png", data=PNG_BYTES),
        )
    assert _stored_images(sessions) == []


def test_anyone_reads_the_card_image_of_a_published_report_in_its_country(
    sessions,
) -> None:
    saved = _published(sessions)
    service = published_report_service(sessions)
    _upload(service, saved, PNG_BYTES)

    image = service.get_published_report_image(
        country_id="us", user_report_id=saved.user_report_id
    )

    assert (image.media_type, image.sha256, image.data) == (
        "image/png",
        hashlib.sha256(PNG_BYTES).hexdigest(),
        PNG_BYTES,
    )
    with pytest.raises(PublishedImageNotFoundError):
        service.get_published_report_image(
            country_id="uk", user_report_id=saved.user_report_id
        )


def test_anyone_reads_the_card_images_type_and_digest_alone(sessions) -> None:
    saved = _published(sessions)
    service = published_report_service(sessions)
    _upload(service, saved, PNG_BYTES)

    summary = service.get_published_report_image_summary(
        country_id="us", user_report_id=saved.user_report_id
    )

    assert summary == PublishedImageSummary(
        media_type="image/png", sha256=hashlib.sha256(PNG_BYTES).hexdigest()
    )
    with pytest.raises(PublishedImageNotFoundError):
        service.get_published_report_image_summary(
            country_id="uk", user_report_id=saved.user_report_id
        )


def test_a_page_without_a_card_image_has_none_to_read(sessions) -> None:
    saved = _published(sessions)
    with sessions.begin() as session:
        unpublished = store_saved_report(session)
    service = published_report_service(sessions)

    for user_report_id in (saved.user_report_id, unpublished.user_report_id):
        with pytest.raises(PublishedImageNotFoundError):
            service.get_published_report_image(
                country_id="us", user_report_id=user_report_id
            )
        with pytest.raises(PublishedImageNotFoundError):
            service.get_published_report_image_summary(
                country_id="us", user_report_id=user_report_id
            )


def test_withdrawing_deletes_the_card_image(sessions) -> None:
    saved = _published(sessions)
    service = published_report_service(sessions)
    _upload(service, saved, PNG_BYTES)

    service.withdraw_publication(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
    )

    assert _stored_images(sessions) == []
