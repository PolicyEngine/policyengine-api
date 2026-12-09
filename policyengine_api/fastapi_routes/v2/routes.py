"""Compose the native API v2 resource routes."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Request
from starlette.responses import JSONResponse

from policyengine_api.fastapi_routes.v2.admin_invitations.routes import (
    build_v2_admin_invitation_router,
)
from policyengine_api.fastapi_routes.v2.admin_users.routes import (
    build_v2_admin_user_router,
)
from policyengine_api.fastapi_routes.v2.countries.routes import (
    build_v2_country_router,
)
from policyengine_api.fastapi_routes.v2.dynamics.routes import (
    build_v2_dynamic_router,
)
from policyengine_api.fastapi_routes.v2.errors_support import V2ErrorResponse
from policyengine_api.fastapi_routes.v2.household_calculations.routes import (
    build_v2_household_calculation_router,
)
from policyengine_api.fastapi_routes.v2.household_run_calculations.routes import (
    build_v2_household_run_calculation_router,
)
from policyengine_api.fastapi_routes.v2.households.routes import (
    build_v2_household_router,
)
from policyengine_api.fastapi_routes.v2.me.routes import build_v2_me_router
from policyengine_api.fastapi_routes.v2.me.user_type_routes import (
    build_v2_me_user_type_router,
)
from policyengine_api.fastapi_routes.v2.metadata.catalog_routes import (
    build_v2_model_catalog_router,
)
from policyengine_api.fastapi_routes.v2.metadata.dynamic_parameter_routes import (
    build_v2_dynamic_parameter_router,
)
from policyengine_api.fastapi_routes.v2.metadata.geography_routes import (
    build_v2_metadata_geography_router,
)
from policyengine_api.fastapi_routes.v2.metadata.model_routes import (
    build_v2_metadata_model_router,
)
from policyengine_api.fastapi_routes.v2.metadata.parameter_routes import (
    build_v2_metadata_parameter_router,
)
from policyengine_api.fastapi_routes.v2.policies.routes import build_v2_policy_router
from policyengine_api.fastapi_routes.v2.published_reports.image_routes import (
    build_v2_publication_image_router,
    build_v2_published_report_image_router,
)
from policyengine_api.fastapi_routes.v2.published_reports.listing_routes import (
    build_v2_published_report_listing_router,
)
from policyengine_api.fastapi_routes.v2.published_reports.routes import (
    build_v2_published_report_router,
    build_v2_user_report_publication_router,
)
from policyengine_api.fastapi_routes.v2.reports.routes import build_v2_report_router
from policyengine_api.fastapi_routes.v2.simulations.routes import (
    build_v2_simulation_router,
)
from policyengine_api.fastapi_routes.v2.user_dynamics.routes import (
    build_v2_user_dynamic_router,
)
from policyengine_api.fastapi_routes.v2.user_households.routes import (
    build_v2_user_household_router,
)
from policyengine_api.fastapi_routes.v2.user_policies.routes import (
    build_v2_user_policy_router,
)
from policyengine_api.fastapi_routes.v2.user_report_households.routes import (
    build_v2_user_report_household_router,
)
from policyengine_api.fastapi_routes.v2.user_reports.routes import (
    build_v2_shared_report_router,
    build_v2_team_report_router,
    build_v2_user_report_router,
)
from policyengine_api.fastapi_routes.v2.user_simulations.routes import (
    build_v2_user_simulation_router,
)

if TYPE_CHECKING:
    from policyengine_api.fastapi_routes.dependencies import NativeRouteDependencies


def build_v2_router(
    dependencies: NativeRouteDependencies,
) -> APIRouter:
    """Build isolated resource routes without loading v2 configuration."""
    router = APIRouter()
    router.include_router(build_v2_me_router(dependencies))
    router.include_router(build_v2_me_user_type_router(dependencies))
    router.include_router(build_v2_admin_user_router(dependencies))
    router.include_router(build_v2_admin_invitation_router(dependencies))
    router.include_router(build_v2_user_report_router(dependencies))
    router.include_router(build_v2_shared_report_router(dependencies))
    router.include_router(build_v2_team_report_router(dependencies))
    router.include_router(build_v2_user_report_household_router(dependencies))
    router.include_router(build_v2_user_report_publication_router(dependencies))
    router.include_router(build_v2_published_report_listing_router(dependencies))
    router.include_router(build_v2_published_report_router(dependencies))
    router.include_router(build_v2_publication_image_router(dependencies))
    router.include_router(build_v2_published_report_image_router(dependencies))
    router.include_router(build_v2_user_simulation_router(dependencies))
    router.include_router(build_v2_user_household_router(dependencies))
    router.include_router(build_v2_user_policy_router(dependencies))
    router.include_router(build_v2_user_dynamic_router(dependencies))
    router.include_router(build_v2_household_router(dependencies))
    router.include_router(build_v2_household_calculation_router(dependencies))
    router.include_router(build_v2_household_run_calculation_router(dependencies))
    router.include_router(build_v2_policy_router(dependencies))
    router.include_router(build_v2_dynamic_router(dependencies))
    router.include_router(build_v2_report_router(dependencies))
    router.include_router(build_v2_simulation_router(dependencies))
    router.include_router(build_v2_country_router(dependencies))
    router.include_router(build_v2_metadata_model_router(dependencies))
    router.include_router(build_v2_metadata_parameter_router(dependencies))
    router.include_router(build_v2_dynamic_parameter_router(dependencies))
    router.include_router(build_v2_metadata_geography_router(dependencies))
    router.include_router(build_v2_model_catalog_router(dependencies))

    @router.get(
        "/v2/openapi.json",
        include_in_schema=False,
        summary="OpenAPI document for native v2 resources",
    )
    def v2_preview_openapi(request: Request) -> JSONResponse:
        schema = request.app.openapi()
        preview_schema = {
            **schema,
            "paths": {
                path: operation
                for path, operation in schema.get("paths", {}).items()
                if path.startswith("/v2/")
            },
        }
        return JSONResponse(preview_schema)

    @router.get(
        "/v2",
        response_model=V2ErrorResponse,
        status_code=404,
        include_in_schema=False,
    )
    def unsupported_v2_root() -> V2ErrorResponse:
        return V2ErrorResponse(message="API v2 resource was not found")

    @router.api_route(
        "/v2",
        methods=["POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
        response_model=V2ErrorResponse,
        status_code=405,
        include_in_schema=False,
    )
    def unsupported_v2_root_method() -> V2ErrorResponse:
        return V2ErrorResponse(message="API v2 resource does not support this method")

    @router.get(
        "/v2/{resource_path:path}",
        response_model=V2ErrorResponse,
        status_code=404,
        include_in_schema=False,
    )
    def unsupported_resource(resource_path: str) -> V2ErrorResponse:
        return V2ErrorResponse(
            message=f"API v2 resource {resource_path!r} was not found"
        )

    @router.api_route(
        "/v2/{resource_path:path}",
        methods=["POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
        response_model=V2ErrorResponse,
        status_code=405,
        include_in_schema=False,
    )
    def unsupported_method(resource_path: str) -> V2ErrorResponse:
        return V2ErrorResponse(
            message=f"API v2 resource {resource_path!r} does not support this method"
        )

    return router
