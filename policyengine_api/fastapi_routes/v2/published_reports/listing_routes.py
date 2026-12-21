"""The native FastAPI route that lists published reports for the research page.

Anyone lists a country's published reports, with no credential, as the
website's research page shows them among its posts: one card per page, with
its slug, title, summary, author IDs, tags, the date its report data last changed
and its card image's type and SHA-256, newest report data first. With a slug,
the listing holds the one page that has or had it, so a page is found by its
address.
"""

# No postponed annotations: FastAPI resolves each route's dependency
# annotations at runtime.
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from starlette.responses import JSONResponse

from policyengine_api.data.v2.settings import V2ConfigurationError
from policyengine_api.fastapi_routes.dependencies import NativeRouteDependencies
from policyengine_api.fastapi_routes.query_parameters import query_dependency
from policyengine_api.fastapi_routes.v2.errors_support import (
    V2ErrorMapping,
    V2ErrorResponse,
)
from policyengine_api.fastapi_routes.v2.published_reports.response_models import (
    PublishedReportPageResponse,
    PublishedReportPageResult,
)
from policyengine_api.fastapi_routes.v2.published_reports.service_support import (
    published_report_service_factory,
)
from policyengine_api.fastapi_routes.v2.simulation_resources_support import (
    simulation_resource_operation,
)
from policyengine_api.query_parameters import PublishedReportCollectionQuery
from policyengine_api.services.v2.published_reports.validators import (
    PublishedReportStorageError,
)

_LISTING_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: {
        "model": V2ErrorResponse,
        "description": "The query does not match the schema.",
    },
    500: {
        "model": V2ErrorResponse,
        "description": "The published reports could not be listed.",
    },
    503: {
        "model": V2ErrorResponse,
        "description": "V2 report storage is unavailable.",
    },
}
_LISTING_ERROR_MAPPINGS = (
    V2ErrorMapping(
        (PublishedReportStorageError, V2ConfigurationError),
        503,
        "V2 report storage is unavailable",
    ),
)

PublishedReportCollectionQueryDependency = Annotated[
    PublishedReportCollectionQuery,
    Depends(query_dependency(PublishedReportCollectionQuery)),
]


def build_v2_published_report_listing_router(
    dependencies: NativeRouteDependencies,
) -> APIRouter:
    """Build the credential-free listing of published reports."""
    router = APIRouter(prefix="/v2", responses=_LISTING_ERROR_RESPONSES)
    service_factory = published_report_service_factory(dependencies)

    @router.get(
        "/published-reports",
        response_model=PublishedReportPageResponse,
        summary="List a country's published reports as research-page cards",
        description=(
            "Needs no credential and never provisions a user. Returns one "
            "page of the country's published reports, newest report data "
            "first: each card's id (the saved report's ID), slug (the page's "
            "current one, the last part of its address), title (the saved "
            "report's name), summary, author IDs from the "
            "website's authors.json, tags, report_data_last_modified (when "
            "the page last moved to a newer run; an edit of its text or card "
            "image doesn't change it) and image (the card image's media type "
            "and SHA-256, or null). Nothing of the owner's is listed. With "
            "slug, the page holds only the country's published report that "
            "has that slug or had it before, or nothing; a card whose slug "
            "differs from the one asked for has moved to it. When "
            "has_more is true, ask for the next page with offset + limit."
        ),
    )
    def list_published_reports(
        query: PublishedReportCollectionQueryDependency,
    ) -> PublishedReportPageResponse | JSONResponse:
        def read() -> PublishedReportPageResponse:
            page = service_factory().list_published_reports(
                country_id=query.country_id,
                slug=query.slug,
                offset=query.offset,
                limit=query.limit,
            )
            return PublishedReportPageResponse(
                result=PublishedReportPageResult.from_page(page)
            )

        return simulation_resource_operation(
            read,
            _LISTING_ERROR_MAPPINGS,
            refusals=(),
            event="v2_published_report_listing_failed",
            fallback_message="V2 published report listing failed",
        )

    return router
