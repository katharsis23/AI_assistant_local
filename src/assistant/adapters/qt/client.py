"""Transport-independent typed client for the local assistant API.

This module owns the wire protocol (``httpx`` over the Unix domain socket from
ADR-023) and is the only place the Qt adapter learns HTTP. It imports no Qt, so
it is importable and testable on its own; the Qt boundary lives in
:mod:`assistant.adapters.qt.bridge` and :mod:`assistant.adapters.qt.app`.

Every call reuses the Pydantic DTOs shared with the HTTP routes: a 2xx body is
parsed into the declared model, and an ``ErrorResponse`` body is turned back
into the matching :class:`~assistant.errors.AssistantError` subclass, so the
bridge and QML never see a raw dict or status code.

Design: ``docs/architecture/QT_CLIENT.md`` §5.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from assistant.api import (
    AssistantError,
    Chat,
    ChatRequest,
    ChatResult,
    ConfigError,
    CreateChatRequest,
    ErrorResponse,
    HealthReport,
    InvalidProviderResponse,
    InvalidRequest,
    MemoryEntry,
    MemoryIndexError,
    NotFound,
    Persona,
    ProviderError,
    ProviderTimeout,
    ProviderUnavailable,
    RememberRequest,
    StorageError,
    StoredMessage,
    TransportError,
    UnsupportedCapability,
)

ModelT = TypeVar("ModelT", bound=BaseModel)

_CONNECT_HINT = (
    "Cannot reach the assistant API over the local socket. "
    "Start it with `python -m assistant.adapters.fastapi`."
)
_MALFORMED = "The assistant API returned a malformed response."

# Stable error code -> exception class, mirroring http_errors._STATUS_BY_CODE.
_ERRORS: dict[str, type[AssistantError]] = {
    cls.code: cls
    for cls in (
        ConfigError,
        InvalidRequest,
        NotFound,
        ProviderError,
        ProviderUnavailable,
        ProviderTimeout,
        UnsupportedCapability,
        InvalidProviderResponse,
        StorageError,
        MemoryIndexError,
        TransportError,
    )
}

# Generous read timeout: one turn may wait on a slow local model.
_DEFAULT_TIMEOUT = httpx.Timeout(connect=5.0, read=300.0, write=30.0, pool=5.0)


def _error_from(response: httpx.Response) -> AssistantError:
    """Turn a non-2xx ``ErrorResponse`` body into the matching typed error."""
    try:
        body = ErrorResponse.model_validate_json(response.content)
    except ValidationError:
        return AssistantError(
            f"The assistant API returned HTTP {response.status_code}."
        )
    error_cls = _ERRORS.get(body.code)
    if error_cls is None:
        return AssistantError(body.message, code=body.code)
    return error_cls(body.message)


class AssistantClient:
    """Async client bound to the local API over a Unix socket or loopback TCP.

    Pass ``socket_path`` for the production Unix-socket transport, or
    ``base_url`` for the explicit ``transport.tcp_debug`` fallback.
    """

    def __init__(
        self,
        *,
        socket_path: Path | None = None,
        base_url: str | None = None,
        timeout: httpx.Timeout | None = None,
    ) -> None:
        if socket_path is None and base_url is None:
            raise ValueError("Provide socket_path (production) or base_url (debug).")
        transport = (
            httpx.AsyncHTTPTransport(uds=str(socket_path))
            if socket_path is not None
            else None
        )
        self._client = httpx.AsyncClient(
            transport=transport,
            base_url=base_url or "http://localhost",
            timeout=timeout or _DEFAULT_TIMEOUT,
        )

    async def __aenter__(self) -> AssistantClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the owned HTTP client and its connection pool."""
        await self._client.aclose()

    # -- transport plumbing --------------------------------------------------

    async def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Perform one request, translating transport and HTTP errors."""
        try:
            response = await self._client.request(method, path, **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise TransportError(_CONNECT_HINT) from exc
        except httpx.HTTPError as exc:  # read/write timeout, protocol failure
            raise AssistantError(f"The assistant API request failed: {exc}") from exc
        if response.is_error:
            raise _error_from(response)
        return response

    async def _model(
        self, model: type[ModelT], method: str, path: str, **kwargs: Any
    ) -> ModelT:
        response = await self._send(method, path, **kwargs)
        try:
            return model.model_validate_json(response.content)
        except ValidationError as exc:
            raise AssistantError(_MALFORMED) from exc

    async def _models(
        self, model: type[ModelT], method: str, path: str, **kwargs: Any
    ) -> list[ModelT]:
        response = await self._send(method, path, **kwargs)
        try:
            items = json.loads(response.content)
            return [model.model_validate(item) for item in items]
        except (ValueError, TypeError, ValidationError) as exc:
            raise AssistantError(_MALFORMED) from exc

    # -- operations (one coroutine per route) --------------------------------

    async def health(self) -> HealthReport:
        return await self._model(HealthReport, "GET", "/health")

    async def chat(self, request: ChatRequest) -> ChatResult:
        return await self._model(
            ChatResult, "POST", "/chat", json=request.model_dump(mode="json")
        )

    async def create_chat(self, request: CreateChatRequest) -> Chat:
        return await self._model(
            Chat, "POST", "/chats", json=request.model_dump(mode="json")
        )

    async def list_chats(self) -> list[Chat]:
        return await self._models(Chat, "GET", "/chats")

    async def get_history(self, chat_id: str, limit: int = 50) -> list[StoredMessage]:
        return await self._models(
            StoredMessage, "GET", f"/chats/{chat_id}/messages", params={"limit": limit}
        )

    async def delete_chat(self, chat_id: str) -> None:
        await self._send("DELETE", f"/chats/{chat_id}")

    async def list_personas(self) -> list[Persona]:
        return await self._models(Persona, "GET", "/personas")

    async def get_persona(self, persona_id: str) -> Persona:
        return await self._model(Persona, "GET", f"/personas/{persona_id}")

    async def save_persona(self, persona: Persona) -> Persona:
        return await self._model(
            Persona,
            "PUT",
            f"/personas/{persona.id}",
            json=persona.model_dump(mode="json"),
        )

    async def delete_persona(self, persona_id: str) -> None:
        await self._send("DELETE", f"/personas/{persona_id}")

    async def list_memories(self, persona_id: str | None = None) -> list[MemoryEntry]:
        params = {"persona_id": persona_id} if persona_id else None
        return await self._models(MemoryEntry, "GET", "/memories", params=params)

    async def remember(self, request: RememberRequest) -> MemoryEntry:
        return await self._model(
            MemoryEntry, "POST", "/memories", json=request.model_dump(mode="json")
        )

    async def delete_memory(self, memory_id: str) -> None:
        await self._send("DELETE", f"/memories/{memory_id}")
