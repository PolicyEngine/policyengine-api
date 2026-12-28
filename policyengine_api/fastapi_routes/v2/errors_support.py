"""Shared error response contract for all native API v2 routes."""

from collections.abc import Callable, Mapping, Sequence
from typing import Annotated, Literal, NamedTuple, TypeVar

from pydantic import BaseModel, ConfigDict, StringConstraints
from starlette.responses import JSONResponse

BEARER_CHALLENGE = "Bearer"
INVALID_TOKEN_BEARER_CHALLENGE = 'Bearer error="invalid_token"'  # noqa: S105  # a WWW-Authenticate challenge, not a secret


class V2RequestTooLargeError(ValueError):
    """Raised when an API v2 request exceeds its documented byte limit."""


class V2AuthenticationRequiredError(Exception):
    """Raised when a user route has no valid bearer access token (401)."""

    def __init__(self, message: str, *, invalid_token: bool = False) -> None:
        """Choose the WWW-Authenticate challenge sent with the 401.

        ``invalid_token`` marks a credential that was sent but rejected, which the
        challenge reports as ``error="invalid_token"``.
        """
        super().__init__(message)
        self.challenge = (
            INVALID_TOKEN_BEARER_CHALLENGE if invalid_token else BEARER_CHALLENGE
        )


class V2PermissionDeniedError(Exception):
    """Raised when an authenticated principal may not use a route (403)."""


class V2AuthenticationUnavailableError(Exception):
    """Raised when this deployment cannot authenticate users (503)."""


class V2ErrorResponse(BaseModel):
    """Strict error response shared by every API v2 resource."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["error"] = "error"
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class V2CodedErrorResponse(V2ErrorResponse):
    """An error that also names its reason with a stable ``code``.

    Clients choose what to do from ``code``, not from ``message``, which is
    for people and may change.
    """

    code: Annotated[str, StringConstraints(min_length=1, max_length=64)]


class V2MissingParametersErrorResponse(V2ErrorResponse):
    """A refused calculation whose policy or dynamic sets parameters the catalog lacks.

    ``missing_parameters`` names each parameter the policy or dynamic sets
    that the running catalog version does not have, sorted; the calculation
    would otherwise run without those values.
    """

    code: Literal["missing_parameters"] = "missing_parameters"
    missing_parameters: list[str]


class V2UnknownVariablesErrorResponse(V2ErrorResponse):
    """A refused calculation listing variables the catalog lacks.

    ``unknown_variables`` names each variable the calculation lists that the
    running catalog version does not have, sorted.
    """

    code: Literal["unknown_variables"] = "unknown_variables"
    unknown_variables: list[str]


def v2_error_response(
    status_code: int,
    message: str,
    *,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Serialize one API v2 error without resource-path dispatch."""
    error = V2ErrorResponse(message=message)
    return JSONResponse(
        status_code=status_code,
        content=error.model_dump(mode="json"),
        headers=dict(headers) if headers is not None else None,
    )


def v2_coded_error_response(
    status_code: int,
    message: str,
    code: str,
    *,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Serialize one API v2 error that names its reason with ``code``."""
    error = V2CodedErrorResponse(message=message, code=code)
    return JSONResponse(
        status_code=status_code,
        content=error.model_dump(mode="json"),
        headers=dict(headers) if headers is not None else None,
    )


def v2_missing_parameters_response(
    message: str, missing_parameters: Sequence[str]
) -> JSONResponse:
    """Serialize a 422 refusing a policy or dynamic the catalog lacks parameters of."""
    error = V2MissingParametersErrorResponse(
        message=message, missing_parameters=list(missing_parameters)
    )
    return JSONResponse(status_code=422, content=error.model_dump(mode="json"))


def v2_unknown_variables_response(
    message: str, unknown_variables: Sequence[str]
) -> JSONResponse:
    """Serialize a 422 refusing a calculation that lists variables the catalog lacks."""
    error = V2UnknownVariablesErrorResponse(
        message=message, unknown_variables=list(unknown_variables)
    )
    return JSONResponse(status_code=422, content=error.model_dump(mode="json"))


OperationT = TypeVar("OperationT")


class V2ErrorMapping(NamedTuple):
    """The API v2 error response for one family of service errors.

    Without a ``message``, the response carries the error's own message. With
    a ``code``, it also names its reason with it (``V2CodedErrorResponse``).
    """

    error_types: tuple[type[Exception], ...]
    status_code: int
    message: str | None = None
    code: str | None = None


def run_v2_operation(
    operation: Callable[[], OperationT],
    error_mappings: Sequence[V2ErrorMapping],
    *,
    fallback_message: str,
) -> OperationT | JSONResponse:
    """Run ``operation``, answering a failure with the first matching v2 error.

    A failure that no mapping matches becomes a 500 with ``fallback_message``,
    so no unexpected detail reaches the response.
    """
    try:
        return operation()
    except Exception as error:  # noqa: BLE001  # return a secret-safe typed error
        for mapping in error_mappings:
            if isinstance(error, mapping.error_types):
                message = str(error) if mapping.message is None else mapping.message
                if mapping.code is not None:
                    return v2_coded_error_response(
                        mapping.status_code, message, mapping.code
                    )
                return v2_error_response(mapping.status_code, message)
        return v2_error_response(500, fallback_message)
