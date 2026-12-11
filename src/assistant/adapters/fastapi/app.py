"""FastAPI transport adapter (thin).

Routes validate/translate DTOs and call the ``Assistant`` facade. No
orchestration, retrieval or provider selection lives here
(``TRANSPORT_UI.md``; ADR-018). Start with::

    uvicorn assistant.adapters.fastapi.app:create_app --factory

Planned (ADR-023): serve the same app over a Unix domain socket by default
(``uvicorn ... --uds "$XDG_RUNTIME_DIR/assistant/api.sock"``) instead of a TCP
port, with loopback TCP kept only as an explicit debugging fallback.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI

from assistant.api import Assistant, build_assistant
from assistant.config.settings import Settings, load_settings

# NOTE: Perhaps singleton classes we may want to store in the app state (``app.state``) instead of a closure dict.


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the ASGI app (use uvicorn's ``--factory`` flag)."""
    resolved = settings or load_settings()
    holder: dict[str, Assistant] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        holder["assistant"] = build_assistant(resolved)
        try:
            yield
        finally:
            await holder["assistant"].close()
            holder.clear()

    app = FastAPI(
        title="AI Framework Assistant",
        version="0.1.0",
        lifespan=lifespan,
    )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        report = await holder["assistant"].health()
        return report.model_dump()

    return app
