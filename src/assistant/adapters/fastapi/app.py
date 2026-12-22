"""FastAPI transport adapter (thin).

Routes validate/translate DTOs and call the ``Assistant`` facade. No
orchestration, retrieval or provider selection lives here
(``TRANSPORT_UI.md``; ADR-018).

Two ways to start it:

* ``python -m assistant.adapters.fastapi`` — the supported runner; serves a
  Unix domain socket by default (ADR-023, see ``server.py``).
* ``uvicorn assistant.adapters.fastapi.app:create_app --factory`` — debugging
  only; uvicorn then binds TCP itself and the socket permissions are lost.
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request

from assistant.adapters.fastapi.http_errors import (
    install_error_handlers,
    internal_error_response,
)
from assistant.adapters.fastapi.routes import router
from assistant.api import Assistant, build_assistant
from assistant.config.settings import Settings, load_settings
from assistant.logging import get_logger

logger = get_logger("server")

#: Injected by tests to swap the composition root (fakes instead of providers).
AssistantFactory = Callable[[], Awaitable[Assistant]]

API_TITLE = "AI Framework Assistant"
API_VERSION = "0.1.1-alpha.0"


def create_app(
    settings: Settings | None = None,
    *,
    assistant_factory: AssistantFactory | None = None,
) -> FastAPI:
    """Build the ASGI app; the facade lives in ``app.state`` during a request.

    ``assistant_factory`` exists for tests and embedding: without it the app
    calls :func:`assistant.bootstrap.build_assistant`, which also runs the
    migrations and seeds the default persona (ADR-024).
    """
    resolved = settings or load_settings()

    async def build() -> Assistant:
        if assistant_factory is not None:
            return await assistant_factory()
        return await build_assistant(resolved)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logger.info("starting the assistant application")
        try:
            assistant = await build()
        except Exception:
            logger.exception("assistant startup failed")
            raise
        app.state.assistant = assistant
        logger.info("assistant application ready")
        try:
            yield
        finally:
            app.state.assistant = None
            logger.info("stopping the assistant application")
            await assistant.close()
            logger.info("assistant application stopped")

    app = FastAPI(title=API_TITLE, version=API_VERSION, lifespan=lifespan)
    install_error_handlers(app)
    app.include_router(router)

    @app.middleware("http")
    async def log_requests(request: Request, call_next: Callable[..., Any]) -> Any:
        """Report every API exchange and make unexpected failures diagnosable.

        Successful responses are logged at ``INFO`` (``5xx`` typed errors at
        ``WARNING``). An exception that bypasses the ``AssistantError`` tree is
        logged with its traceback and returned as the shared
        ``internal_error`` envelope, so a client sees a typed error instead of
        Starlette's bare ``500 Internal Server Error``. The request id links the
        two.
        """
        request_id = uuid4().hex[:8]
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception as exc:
            elapsed = (time.perf_counter() - started) * 1000
            logger.exception(
                "[%s] %s %s failed after %.1f ms",
                request_id,
                request.method,
                request.url.path,
                elapsed,
            )
            response = internal_error_response(exc, request_id)
        else:
            elapsed = (time.perf_counter() - started) * 1000
            level = logging.WARNING if response.status_code >= 500 else logging.INFO
            logger.log(
                level,
                "[%s] %s %s -> %d (%.1f ms)",
                request_id,
                request.method,
                request.url.path,
                response.status_code,
                elapsed,
            )
        response.headers["X-Request-ID"] = request_id
        return response

    @app.get("/", include_in_schema=False)
    async def index() -> dict[str, Any]:
        """Tiny discovery document: the API is local, not a public web app."""
        return {
            "name": API_TITLE,
            "version": API_VERSION,
            "docs": "/docs",
            "health": "/health",
            "diagnostics": "/diagnostics",
            "chat_stream": "/chat/stream",
        }

    return app
