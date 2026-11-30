"""Native FastAPI routes for a published report's card image.

The owner of a published report, when author or admin (403 below author),
uploads its card image as the raw request body and removes it; the research
page's listing card shows it. The image is a PNG, JPEG or WebP of at most
1 MiB, recognised by its first bytes, which must agree with the request's
Content-Type (415 otherwise); never SVG, which can carry scripts. Anyone
reads the image, with no credential: its ETag is its SHA-256, it may be
reused for five minutes, and headers keep a browser from treating it as
anything but an image or running anything in it.
"""

# No postponed annotations: FastAPI resolves each route's dependency
# annotations at runtime, and the author check is a dependency local to the
# router builder.
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from starlette.responses import JSONResponse, Response

from policyengine_api.data.v2.models import UserType
from policyengine_api.data.v2.models.published_reports import (
    MAXIMUM_PUBLISHED_IMAGE_BYTES,
    PUBLISHED_IMAGE_MEDIA_TYPES,
)
from policyengine_api.data.v2.settings import V2ConfigurationError
from policyengine_api.fastapi_routes.dependencies import NativeRouteDependencies
from policyengine_api.fastapi_routes.v2.errors_support import (
    V2ErrorMapping,
    V2ErrorResponse,
)
from policyengine_api.fastapi_routes.v2.metadata.route_support import (
    CACHEABLE_VARY_VALUES,
    names_entity_tag,
)
from policyengine_api.fastapi_routes.v2.published_reports.response_models import (
    PublicationImageDetailResponse,
    PublicationImageDetailResult,
    PublicationImageItem,
)
from policyengine_api.fastapi_routes.v2.published_reports.service_support import (
    CountryQueryDependency,
    published_report_service_factory,
    user_type_service_factory,
)
from policyengine_api.fastapi_routes.v2.simulation_resources_support import (
    simulation_resource_operation,
)
from policyengine_api.fastapi_routes.v2.user_resources_support import (
    USER_RESOURCE_ERROR_RESPONSES,
    request_size_limit,
    user_resource_operation,
)
from policyengine_api.fastapi_routes.v2.user_type_support import (
    minimum_user_type_dependency,
)
from policyengine_api.services.v2.identity.types import AccountPrincipal
from policyengine_api.services.v2.published_reports.types import (
    PublishedImageUpload,
)
from policyengine_api.services.v2.published_reports.validators import (
    PublishedImageNotFoundError,
    PublishedReportStorageError,
)

enforce_image_request_size = request_size_limit(
    MAXIMUM_PUBLISHED_IMAGE_BYTES, label="1 MiB"
)

# Each image response may be reused for five minutes: a replaced image shows
# within that, and a reader whose If-None-Match names its ETag gets 304.
IMAGE_MAX_AGE_SECONDS = 300
# The image is served from API v1's own origin, so a browser that opens it
# directly must neither guess another type from its bytes nor run anything.
IMAGE_SAFETY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
}

_IMAGE_CONTENT: dict[str, Any] = {
    media_type: {"schema": {"type": "string", "format": "binary"}}
    for media_type in PUBLISHED_IMAGE_MEDIA_TYPES
}
_OWNER_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: USER_RESOURCE_ERROR_RESPONSES[401],
    413: {
        "model": V2ErrorResponse,
        "description": "The request body is larger than 1 MiB.",
    },
    403: {
        "model": V2ErrorResponse,
        "description": (
            "Changing a card image needs an author or admin; machine "
            "(client-credentials) principals are not permitted."
        ),
    },
    422: {
        "model": V2ErrorResponse,
        "description": "The ID or the query does not match the schema.",
    },
    500: USER_RESOURCE_ERROR_RESPONSES[500],
    503: USER_RESOURCE_ERROR_RESPONSES[503],
}
_UPLOAD_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {
        "model": V2ErrorResponse,
        "description": (
            "The saved report does not exist, belongs to another user, or is "
            "not published."
        ),
    },
    413: {
        "model": V2ErrorResponse,
        "description": "The image is larger than 1 MiB.",
    },
    415: {
        "model": V2ErrorResponse,
        "description": (
            "The body is not a PNG, JPEG or WebP image, or the Content-Type "
            "does not name its type."
        ),
    },
}
_REMOVAL_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {
        "model": V2ErrorResponse,
        "description": (
            "The saved report does not exist, belongs to another user or is "
            "not published, or the page has no card image."
        ),
    },
}
_IMAGE_RESPONSE_HEADERS: dict[str, Any] = {
    "ETag": {
        "description": "The image's SHA-256 in lower-case hexadecimal, quoted.",
        "schema": {"type": "string"},
    },
    "Cache-Control": {
        "description": "public, max-age=300.",
        "schema": {"type": "string"},
    },
    "Vary": {
        "description": (
            "Origin, Accept-Encoding: caches keep responses apart by origin "
            "and by the encoding a reader accepts."
        ),
        "schema": {"type": "string"},
    },
    "X-Content-Type-Options": {
        "description": "nosniff: a browser never takes the image for another type.",
        "schema": {"type": "string"},
    },
    "Content-Security-Policy": {
        "description": (
            "default-src 'none'; sandbox: an image opened directly loads and "
            "runs nothing."
        ),
        "schema": {"type": "string"},
    },
}
_PUBLIC_IMAGE_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "content": _IMAGE_CONTENT,
        "description": "The card image, as its author uploaded it.",
        "headers": _IMAGE_RESPONSE_HEADERS,
    },
    304: {
        "description": (
            "Not modified: If-None-Match names the current ETag. No body is sent."
        ),
        "headers": _IMAGE_RESPONSE_HEADERS,
    },
    404: {
        "model": V2ErrorResponse,
        "description": (
            "No published report has this ID in this country, or it has no card image."
        ),
    },
    422: {
        "model": V2ErrorResponse,
        "description": "The ID or the query does not match the schema.",
    },
    500: {
        "model": V2ErrorResponse,
        "description": "The card image read failed.",
    },
    503: {
        "model": V2ErrorResponse,
        "description": "V2 report storage is unavailable.",
    },
}
_PUBLIC_IMAGE_REFUSALS: tuple[type[Exception], ...] = (PublishedImageNotFoundError,)
_PUBLIC_IMAGE_ERROR_MAPPINGS = (
    V2ErrorMapping(_PUBLIC_IMAGE_REFUSALS, 404),
    V2ErrorMapping(
        (PublishedReportStorageError, V2ConfigurationError),
        503,
        "V2 report storage is unavailable",
    ),
)


async def uploaded_image(request: Request) -> PublishedImageUpload:
    """Return the request's raw body and declared Content-Type as an upload."""
    return PublishedImageUpload(
        declared_media_type=request.headers.get("content-type"),
        data=await request.body(),
    )


def build_v2_publication_image_router(
    dependencies: NativeRouteDependencies,
) -> APIRouter:
    """Build the owner's card image routes without opening a connection.

    Authentication and then the 1 MiB body limit are router-level
    dependencies, so a missing or invalid credential is refused first.
    """
    require_user = dependencies.require_user
    require_author = minimum_user_type_dependency(
        require_user, user_type_service_factory(dependencies), UserType.AUTHOR
    )
    router = APIRouter(
        prefix="/v2",
        responses=_OWNER_ERROR_RESPONSES,
        dependencies=[
            Depends(require_user),
            Depends(enforce_image_request_size),
            Depends(require_author),
        ],
    )
    service_factory = published_report_service_factory(dependencies)
    path = "/user-reports/{association_id}/publication/image"

    @router.put(
        path,
        response_model=PublicationImageDetailResponse,
        responses=_UPLOAD_ERROR_RESPONSES,
        openapi_extra={"requestBody": {"required": True, "content": _IMAGE_CONTENT}},
        summary="Upload the card image of the current user's published report",
        description=(
            "Authors and admins only (403 below author). The raw request body "
            "is the image: a PNG, JPEG or WebP of at most 1 MiB (413 above), "
            "recognised by its first bytes, sent with the Content-Type of "
            "its type (415 otherwise; SVG never). Replaces any card image "
            "the page had. The research page's listing card shows it, and "
            "GET /v2/published-reports/{id}/image serves it. Sets the page's "
            "updated_at."
        ),
    )
    def put_publication_image(
        association_id: UUID,
        query: CountryQueryDependency,
        principal: Annotated[AccountPrincipal, Depends(require_user)],
        image: Annotated[PublishedImageUpload, Depends(uploaded_image)],
    ) -> PublicationImageDetailResponse | JSONResponse:
        def upload() -> PublicationImageDetailResponse:
            stored = service_factory().put_publication_image(
                principal=principal,
                country_id=query.country_id,
                user_report_id=association_id,
                image=image,
            )
            return PublicationImageDetailResponse(
                result=PublicationImageDetailResult(
                    item=PublicationImageItem.from_read(stored)
                )
            )

        return user_resource_operation(upload)

    @router.delete(
        path,
        response_model=None,
        status_code=204,
        response_class=Response,
        responses=_REMOVAL_ERROR_RESPONSES,
        summary="Remove the card image of the current user's published report",
        description=(
            "Authors and admins only (403 below author). Deletes the page's "
            "card image (404 when it has none) and sets the page's "
            "updated_at. Withdrawing the page also deletes it."
        ),
    )
    def remove_publication_image(
        association_id: UUID,
        query: CountryQueryDependency,
        principal: Annotated[AccountPrincipal, Depends(require_user)],
    ) -> Response | JSONResponse:
        def remove() -> Response:
            service_factory().remove_publication_image(
                principal=principal,
                country_id=query.country_id,
                user_report_id=association_id,
            )
            return Response(status_code=204)

        return user_resource_operation(remove)

    return router


def _image_headers(sha256: str) -> dict[str, str]:
    """Return a card image response's caching and safety headers."""
    return {
        "ETag": f'"{sha256}"',
        "Cache-Control": f"public, max-age={IMAGE_MAX_AGE_SECONDS}",
        "Vary": ", ".join(CACHEABLE_VARY_VALUES),
        **IMAGE_SAFETY_HEADERS,
    }


def build_v2_published_report_image_router(
    dependencies: NativeRouteDependencies,
) -> APIRouter:
    """Build the credential-free read of a published report's card image."""
    router = APIRouter(prefix="/v2")
    service_factory = published_report_service_factory(dependencies)

    @router.get(
        "/published-reports/{user_report_id}/image",
        response_class=Response,
        responses=_PUBLIC_IMAGE_RESPONSES,
        summary="Read a published report's card image",
        description=(
            "Needs no credential and never provisions a user. Returns the "
            "card image of the published report with this saved report ID in "
            "the country, as its author uploaded it: a PNG, JPEG or WebP. "
            "Its ETag is its SHA-256, which the published report's reads and "
            "listing cards name; it may be reused for five minutes, and a "
            "request whose If-None-Match names the ETag gets 304. 404 when "
            "there is no such published report or it has no card image."
        ),
    )
    def get_published_report_image(
        user_report_id: UUID,
        query: CountryQueryDependency,
        request: Request,
    ) -> Response:
        def read() -> Response:
            service = service_factory()
            held = service.get_published_report_image_summary(
                country_id=query.country_id, user_report_id=user_report_id
            )
            held_headers = _image_headers(held.sha256)
            if names_entity_tag(
                request.headers.get("if-none-match"), held_headers["ETag"]
            ):
                return Response(status_code=304, headers=held_headers)
            # The bytes are read only now; an image replaced since the summary
            # is answered with its own headers.
            image = service.get_published_report_image(
                country_id=query.country_id, user_report_id=user_report_id
            )
            return Response(
                content=image.data,
                media_type=image.media_type,
                headers=_image_headers(image.sha256),
            )

        return simulation_resource_operation(
            read,
            _PUBLIC_IMAGE_ERROR_MAPPINGS,
            refusals=_PUBLIC_IMAGE_REFUSALS,
            event="v2_published_report_image_read_failed",
            fallback_message="V2 published report image read failed",
        )

    return router
