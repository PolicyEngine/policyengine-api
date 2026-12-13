"""The services and query dependency the published-report route modules share."""

# No postponed annotations: FastAPI resolves the query dependency's annotation
# at runtime.
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends

from policyengine_api.fastapi_routes.dependencies import (
    NativeRouteDependencies,
    V2PublishedReportResourceService,
    V2UserTypeResourceService,
    _default_v2_published_report_service_factory,
    _default_v2_user_type_service_factory,
)
from policyengine_api.fastapi_routes.query_parameters import query_dependency
from policyengine_api.query_parameters import CountryQuery

CountryQueryDependency = Annotated[
    CountryQuery, Depends(query_dependency(CountryQuery))
]


def published_report_service_factory(
    dependencies: NativeRouteDependencies,
) -> Callable[[], V2PublishedReportResourceService]:
    """Return the injected published-report service factory, or the default."""
    if dependencies.v2_published_report_service_factory is not None:
        return dependencies.v2_published_report_service_factory
    return _default_v2_published_report_service_factory


def user_type_service_factory(
    dependencies: NativeRouteDependencies,
) -> Callable[[], V2UserTypeResourceService]:
    """Return the injected user-type service factory, or the default."""
    if dependencies.v2_user_type_service_factory is not None:
        return dependencies.v2_user_type_service_factory
    return _default_v2_user_type_service_factory
