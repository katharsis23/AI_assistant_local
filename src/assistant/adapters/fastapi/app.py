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

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI

from assistant.adapters.fastapi.http_errors import install_error_handlers
from assistant.adapters.fastapi.routes import router
from assistant.api import Assistant, build_assistant
from assistant.config.settings import Settings, load_settings

#: Injected by tests to swap the composition root (fakes instead of providers).
AssistantFactory = Callable[[], Awaitable[Assistant]]

API_TITLE = "AI Framework Assistant"
API_VERSION = "0.1.0"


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
        assistant = await build()
        app.state.assistant = assistant
        try:
            yield
        finally:
            app.state.assistant = None
            await assistant.close()

    app = FastAPI(title=API_TITLE, version=API_VERSION, lifespan=lifespan)
    install_error_handlers(app)
    app.include_router(router)

    @app.get("/", include_in_schema=False)
    async def index() -> dict[str, Any]:
        """Tiny discovery document: the API is local, not a public web app."""
        return {
            "name": API_TITLE,
            "version": API_VERSION,
            "docs": "/docs",
            "health": "/health",
        }

    return app
