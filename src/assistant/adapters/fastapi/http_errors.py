"""Error-to-HTTP mapping for the transport adapter (``CLASS_DIAGRAM.md`` §2).

The core raises :class:`~assistant.errors.AssistantError` subclasses that carry
a stable machine-readable ``code``. This module is the only place that maps
those codes to HTTP statuses and to the shared :class:`ErrorResponse` envelope,
so the error contract stays transport-independent and the Qt bridge can reuse
the same codes (ADR-023).
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from assistant.api import AssistantError, ErrorResponse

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


def status_for(code: str) -> int:
    """Return the HTTP status for a stable error code."""
    return _STATUS_BY_CODE.get(code, 500)


def error_response(error: AssistantError) -> JSONResponse:
    """Render one typed error as the shared envelope."""
    body = ErrorResponse(code=error.code, message=error.message)
    return JSONResponse(status_code=status_for(error.code), content=body.model_dump())


async def handle_assistant_error(request: Request, exc: Exception) -> JSONResponse:
    """Translate every ``AssistantError`` into a typed HTTP response."""
    if not isinstance(exc, AssistantError):  # pragma: no cover - defensive
        error = AssistantError(str(exc))
    else:
        error = exc
    return error_response(error)


async def handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    """Report a rejected body/query as ``invalid_request`` instead of a 422 blob."""
    message = "The request payload is invalid."
    if isinstance(exc, RequestValidationError):
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        message = problems or message
    body = ErrorResponse(code="invalid_request", message=message)
    return JSONResponse(status_code=422, content=body.model_dump())


def install_error_handlers(app: FastAPI) -> None:
    """Register the handlers once, while the app is being built."""
    app.add_exception_handler(AssistantError, handle_assistant_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
