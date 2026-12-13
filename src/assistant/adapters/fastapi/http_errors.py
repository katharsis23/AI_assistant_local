"""Error-to-HTTP mapping for the transport adapter (``CLASS_DIAGRAM.md`` §2).

The core raises :class:`~assistant.errors.AssistantError` subclasses that carry
a stable machine-readable ``code``. This module is the only place that maps
those codes to HTTP statuses and to the shared :class:`ErrorResponse` envelope,
so the error contract stays transport-independent and the Qt bridge can reuse
the same codes (ADR-023).
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from assistant.api import AssistantError, ErrorResponse
from assistant.logging import get_logger

logger = get_logger("server")

# Unknown codes fall back to 500: an unmapped failure is a bug on our side.
_STATUS_BY_CODE: dict[str, int] = {
    "invalid_request": 400,
    "not_found": 404,
    "unsupported_capability": 501,
    "provider_unavailable": 503,
    "provider_timeout": 504,
    "invalid_provider_response": 502,
    "provider_error": 502,
    "storage_error": 500,
    "memory_index_error": 500,
    "transport_error": 500,
    "config_error": 500,
    "invalid_config": 500,
    "unknown_provider": 500,
    "assistant_error": 500,
}


#: Code used for an exception that bypassed the typed ``AssistantError`` tree.
INTERNAL_ERROR_CODE = "internal_error"


def status_for(code: str) -> int:
    """Return the HTTP status for a stable error code."""
    return _STATUS_BY_CODE.get(code, 500)


def error_response(error: AssistantError) -> JSONResponse:
    """Render one typed error as the shared envelope."""
    body = ErrorResponse(code=error.code, message=error.message)
    return JSONResponse(status_code=status_for(error.code), content=body.model_dump())


def internal_error_response(
    exc: BaseException, request_id: str | None = None
) -> JSONResponse:
    """Render an unexpected exception as the shared envelope.

    The type and message make the failure diagnosable from the client, while
    the ``request_id`` links the response to the traceback in the server log.
    Provider payloads and secrets are never added here: the exception message
    is the one the core already raised locally.
    """
    detail = type(exc).__name__
    if str(exc):
        detail = f"{detail}: {exc}"
    if request_id is not None:
        detail = f"{detail} (request {request_id})"
    body = ErrorResponse(code=INTERNAL_ERROR_CODE, message=detail)
    return JSONResponse(status_code=500, content=body.model_dump())


async def handle_assistant_error(request: Request, exc: Exception) -> JSONResponse:
    """Translate every ``AssistantError`` into a typed HTTP response.

    Server-side codes (status 500) are logged with their code and message, so a
    typed failure is as diagnosable as an unexpected one. Client-side mistakes
    (4xx) stay at ``DEBUG`` to keep the default log quiet.
    """
    if not isinstance(exc, AssistantError):  # pragma: no cover - defensive
        error = AssistantError(str(exc))
    else:
        error = exc
    response = error_response(error)
    logger.log(
        logging.WARNING if response.status_code >= 500 else logging.DEBUG,
        "%s %s -> %s: %s",
        request.method,
        request.url.path,
        error.code,
        error.message,
    )
    return response


async def handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    """Report a rejected body/query as ``invalid_request`` instead of a 422 blob."""
    message = "The request payload is invalid."
    if isinstance(exc, RequestValidationError):
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        message = problems or message
    logger.debug("request validation failed: %s", message)
    body = ErrorResponse(code="invalid_request", message=message)
    return JSONResponse(status_code=422, content=body.model_dump())


def install_error_handlers(app: FastAPI) -> None:
    """Register the handlers once, while the app is being built."""
    app.add_exception_handler(AssistantError, handle_assistant_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
