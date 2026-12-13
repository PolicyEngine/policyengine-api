"""Shared HTTP conventions for user-owned API v2 resources."""

from __future__ import annotations

import contextlib
import logging
import traceback
from typing import TYPE_CHECKING, Any, NamedTuple, TypeVar

# FastAPI reads the request-size dependency's annotations when routes are
# registered, so Request must exist at runtime.
from fastapi import Request  # noqa: TC002
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from policyengine_api.data.v2.settings import V2ConfigurationError
from policyengine_api.fastapi_routes.v2.errors_support import (
    BEARER_CHALLENGE,
    V2ErrorMapping,
    V2ErrorResponse,
    V2RequestTooLargeError,
    v2_coded_error_response,
    v2_error_response,
)
from policyengine_api.services.v2.associations.validators import (
    AssociationConflictError,
    AssociationLinkNotFoundError,
    AssociationNotFoundError,
    AssociationReferenceConflictError,
)
from policyengine_api.services.v2.identity.validators import (
    StandardUserRequiresSignInError,
)
from policyengine_api.services.v2.legacy_refs.validators import (
    LegacyReferenceNotFoundError,
)
from policyengine_api.services.v2.published_reports.validators import (
    PublishedImageTooLargeError,
    UnsupportedPublishedImageError,
)
from policyengine_api.services.v2.user_accounts.validators import (
    AccountDeletionUnavailableError,
    AccountEditRequiresSignInError,
    AccountIdentityDeletionError,
    AccountNotFoundError,
    TypeChangeNotFoundError,
)
from policyengine_api.services.v2.user_dynamics.validators import (
    AssociationDynamicNotFoundError,
)
from policyengine_api.services.v2.user_households.validators import (
    AssociationHouseholdNotFoundError,
)
from policyengine_api.services.v2.user_invitations.validators import (
    InvitationEmailMismatchError,
    InvitationEmailNotVerifiedError,
    InvitationEmailUnavailableError,
    InvitationNotFoundError,
    InvitationUnavailableError,
    InviterNotAdminError,
)
from policyengine_api.services.v2.user_policies.validators import (
    AssociationPolicyNotFoundError,
)
from policyengine_api.services.v2.user_reports.validators import (
    AssociationReportNotFoundError,
)
from policyengine_api.services.v2.user_simulations.validators import (
    AssociationSimulationNotFoundError,
)
from policyengine_api.services.v2.user_types.validators import (
    AdminUserEmailSearchRefusedError,
    AdminUserProfilesUnavailableError,
    LastAdminDeletionError,
    LastAdminDemotionError,
    SignedInUserNotFoundError,
    UserTypeBelowMinimumError,
    UserTypeChangedError,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    from starlette.responses import JSONResponse

MAXIMUM_USER_WRITE_REQUEST_BYTES = 256 * 1024


def request_size_limit(
    maximum_bytes: int, *, label: str
) -> Callable[[Request], Awaitable[None]]:
    """Build a dependency that bounds declared and actual request body bytes.

    It runs after the router-level authentication dependency, so an
    unauthenticated request still gets 401 first.
    """

    async def enforce(request: Request) -> None:
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                declared_length = int(content_length)
            except ValueError as error:
                msg = "Request Content-Length is invalid"
                raise V2RequestTooLargeError(msg) from error
            if declared_length > maximum_bytes:
                msg = f"Request body exceeds {label}"
                raise V2RequestTooLargeError(msg)
        if len(await request.body()) > maximum_bytes:
            msg = f"Request body exceeds {label}"
            raise V2RequestTooLargeError(msg)

    return enforce


enforce_user_write_request_size = request_size_limit(
    MAXIMUM_USER_WRITE_REQUEST_BYTES, label="256 KiB"
)


USER_RESOURCE_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {
        "model": V2ErrorResponse,
        "description": "The supplied references or countries contradict each other.",
    },
    401: {
        "model": V2ErrorResponse,
        "description": (
            "A valid bearer access token, or a canonical UUID in the "
            "PolicyEngine-Unauthenticated-User header, is required; that UUID "
            "may not name a signed-in account. The response carries "
            "WWW-Authenticate: Bearer."
        ),
    },
    403: {
        "model": V2ErrorResponse,
        "description": (
            "Machine (client-credentials) principals are not permitted, and "
            "unauthenticated users cannot edit account details."
        ),
    },
    404: {
        "model": V2ErrorResponse,
        "description": "The record does not exist or belongs to another user.",
    },
    409: {
        "model": V2ErrorResponse,
        "description": (
            "The change conflicts with stored state, such as a record maintained "
            "by the v1 saved-policy mirror."
        ),
    },
    413: {
        "model": V2ErrorResponse,
        "description": "The request body exceeds 256 KiB.",
    },
    422: {
        "model": V2ErrorResponse,
        "description": (
            "The request does not match the schema, or a referenced v1 artifact "
            "or linked record does not exist."
        ),
    },
    500: {
        "model": V2ErrorResponse,
        "description": "The operation could not be completed.",
    },
    503: {
        "model": V2ErrorResponse,
        "description": "User authentication or persistence is unavailable.",
    },
}

logger = logging.getLogger(__name__)

OperationT = TypeVar("OperationT")


def _log_failure(event: str, error: Exception) -> None:
    """Record a failure without its message.

    Exception messages can carry bound SQL parameters or token claims, so only
    the type and the innermost frame locations are logged. Logging never
    changes the response.
    """
    # Observability must not alter the response.
    with contextlib.suppress(Exception):
        frames = traceback.extract_tb(error.__traceback__)[-8:]
        logger.error(
            event,
            extra={
                "policyengine_attributes": {
                    "error_type": type(error).__name__,
                    "error_frames": "; ".join(
                        f"{frame.filename.rsplit('/', 1)[-1]}:{frame.lineno} "
                        f"in {frame.name}"
                        for frame in frames
                    ),
                }
            },
        )


class UserResourceFailure(NamedTuple):
    """The API v2 error response for one family of user-route service errors.

    Without a ``message``, the response carries the error's own message. A
    ``logged_event`` records the failure, without its message, under that name.
    With ``coded``, the response also carries the error's ``code`` attribute.
    """

    error_types: tuple[type[Exception], ...]
    status_code: int
    message: str | None = None
    headers: Mapping[str, str] | None = None
    logged_event: str | None = None
    coded: bool = False


# Checked in order, so a subclass is listed before any base it shares a status
# with, and IntegrityError before the SQLAlchemyError it specializes.
USER_RESOURCE_FAILURES: tuple[UserResourceFailure, ...] = (
    UserResourceFailure(
        (StandardUserRequiresSignInError,),
        401,
        headers={"WWW-Authenticate": BEARER_CHALLENGE},
    ),
    UserResourceFailure((AccountEditRequiresSignInError,), 403),
    UserResourceFailure((UserTypeBelowMinimumError,), 403),
    # A refused invitation acceptance names its reason with a code.
    UserResourceFailure((InvitationEmailMismatchError,), 403, coded=True),
    UserResourceFailure(
        (InviterNotAdminError, InvitationEmailNotVerifiedError), 409, coded=True
    ),
    UserResourceFailure((InvitationUnavailableError,), 410, coded=True),
    UserResourceFailure((InvitationEmailUnavailableError,), 503, coded=True),
    UserResourceFailure((AssociationReferenceConflictError,), 400),
    # A published report's card image that is too large, or not a PNG, JPEG or
    # WebP image of the type its upload declares.
    UserResourceFailure((PublishedImageTooLargeError,), 413),
    UserResourceFailure((UnsupportedPublishedImageError,), 415),
    UserResourceFailure(
        (
            LegacyReferenceNotFoundError,
            AssociationLinkNotFoundError,
            AdminUserEmailSearchRefusedError,
        ),
        422,
    ),
    UserResourceFailure(
        (
            AssociationNotFoundError,
            AssociationPolicyNotFoundError,
            AssociationDynamicNotFoundError,
            AssociationHouseholdNotFoundError,
            AssociationReportNotFoundError,
            AssociationSimulationNotFoundError,
            AccountNotFoundError,
            SignedInUserNotFoundError,
            InvitationNotFoundError,
            TypeChangeNotFoundError,
        ),
        404,
    ),
    UserResourceFailure(
        (
            AssociationConflictError,
            LastAdminDemotionError,
            LastAdminDeletionError,
            UserTypeChangedError,
        ),
        409,
    ),
    UserResourceFailure(
        (IntegrityError,), 409, "The record conflicts with stored state"
    ),
    UserResourceFailure((AccountIdentityDeletionError,), 502),
    UserResourceFailure(
        (AccountDeletionUnavailableError, AdminUserProfilesUnavailableError), 503
    ),
    # Schema drift and rejected data surface here too, so keep a record.
    UserResourceFailure(
        (V2ConfigurationError, SQLAlchemyError),
        503,
        "V2 user persistence is unavailable",
        logged_event="v2_user_persistence_unavailable",
    ),
)


# The user routes' answers to a database failure, for a user route that maps
# its failures with V2ErrorMapping (``run_v2_operation``) rather than
# ``user_resource_operation``. IntegrityError comes before the
# SQLAlchemyError it specializes.
USER_PERSISTENCE_ERROR_MAPPINGS = (
    V2ErrorMapping((IntegrityError,), 409, "The record conflicts with stored state"),
    V2ErrorMapping((SQLAlchemyError,), 503, "V2 user persistence is unavailable"),
)


def _user_failure_response(error: Exception) -> JSONResponse:
    """Answer a failure with its first matching typed error, or a logged 500."""
    for failure in USER_RESOURCE_FAILURES:
        if isinstance(error, failure.error_types):
            if failure.logged_event is not None:
                _log_failure(failure.logged_event, error)
            message = str(error) if failure.message is None else failure.message
            if failure.coded:
                return v2_coded_error_response(
                    failure.status_code,
                    message,
                    str(getattr(error, "code", "")),
                    headers=failure.headers,
                )
            return v2_error_response(
                failure.status_code, message, headers=failure.headers
            )
    _log_failure("v2_user_operation_failed", error)
    return v2_error_response(500, "V2 user operation failed")


def user_resource_operation(
    operation: Callable[[], OperationT],
) -> OperationT | JSONResponse:
    """Run one service call and map typed failures to secret-safe errors."""
    try:
        return operation()
    except Exception as error:  # noqa: BLE001  # return a secret-safe typed error
        return _user_failure_response(error)
