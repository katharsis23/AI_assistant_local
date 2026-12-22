"""Transport-independent client for the assistant API (ADR-026).

``AssistantClient`` is a :class:`typing.Protocol` describing the operations a
client exposes; it mirrors the ``Assistant`` facade so a client can stand in for
the facade without changing call sites. ``ClientAdapter`` is the concrete client
this project ships: it speaks to the FastAPI transport over the Unix domain
socket (ADR-023) with ``httpx`` and maps every error envelope back to the typed
``AssistantError`` hierarchy.

The contract carries no Qt, Tauri or HTTP detail, so the Qt bridge, the Tauri
client (TypeScript/Rust) and scripts all realise the same operations; switching
the transport therefore never changes the abstraction (ADR-026).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from time import perf_counter
from types import TracebackType
from typing import Any, Protocol

import httpx

from assistant.api import (
    AssistantError,
    Chat,
    ChatRequest,
    ChatResult,
    ChatStreamEvent,
    ConfigError,
    DiagnosticsReport,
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
    StorageError,
    StoredMessage,
    StreamEventType,
    TransportError,
    UnsupportedCapability,
)
from assistant.logging import get_logger

logger = get_logger("transport")

#: Map a stable error ``code`` to the exception the core would have raised.
_EXCEPTION_BY_CODE: dict[str, type[AssistantError]] = {
    "invalid_request": InvalidRequest,
    "not_found": NotFound,
    "unsupported_capability": UnsupportedCapability,
    "provider_unavailable": ProviderUnavailable,
    "provider_timeout": ProviderTimeout,
    "invalid_provider_response": InvalidProviderResponse,
    "provider_error": ProviderError,
    "storage_error": StorageError,
    "memory_index_error": MemoryIndexError,
    "transport_error": TransportError,
    "config_error": ConfigError,
}


class AssistantClient(Protocol):
    """Operations every client exposes (ADR-026).

    The signatures mirror :class:`assistant.api.Assistant`; a client is a
    transport-bound view of the same use cases, not a second API.
    """

    async def health(self) -> HealthReport: ...

    async def diagnostics(self) -> DiagnosticsReport: ...

    async def chat(self, request: ChatRequest) -> ChatResult: ...

    async def chat_stream(
        self, request: ChatRequest
    ) -> AsyncIterator[ChatStreamEvent]: ...

    async def create_chat(self, persona_id: str) -> Chat: ...

    async def list_chats(self) -> list[Chat]: ...

    async def get_history(
        self, chat_id: str, limit: int = 50
    ) -> list[StoredMessage]: ...

    async def delete_chat(self, chat_id: str) -> None: ...

    async def list_personas(self) -> list[Persona]: ...

    async def get_persona(self, persona_id: str) -> Persona: ...

    async def save_persona(self, persona: Persona) -> Persona: ...

    async def delete_persona(self, persona_id: str) -> None: ...

    async def list_memories(
        self, persona_id: str | None = None
    ) -> list[MemoryEntry]: ...

    async def remember(
        self, text: str, persona_id: str | None = None
    ) -> MemoryEntry: ...

    async def delete_memory(self, memory_id: str) -> None: ...


class ClientAdapter:
    """``httpx`` client over the Unix socket, implementing ``AssistantClient``."""

    def __init__(
        self,
        socket_path: str | Path | None = None,
        *,
        timeout: float = 60.0,
    ) -> None:
        self._socket_path = (
            Path(socket_path) if socket_path is not None else _default_socket_path()
        )
        transport = httpx.AsyncHTTPTransport(uds=str(self._socket_path))
        self._client = httpx.AsyncClient(
            transport=transport, base_url="http://localhost", timeout=timeout
        )

    async def __aenter__(self) -> ClientAdapter:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()
        logger.debug("closed the transport to %s", self._socket_path)

    async def _send(
        self,
        method: str,
        url: str,
        *,
        json: Any = None,
        params: Any = None,
    ) -> httpx.Response:
        started = perf_counter()
        try:
            response = await self._client.request(method, url, json=json, params=params)
        except httpx.HTTPError as exc:
            elapsed = (perf_counter() - started) * 1000
            logger.error("%s %s failed after %.1f ms: %s", method, url, elapsed, exc)
            raise TransportError(
                f"Cannot reach the assistant API at {self._socket_path}: {exc} (EC-10)."
            ) from exc
        elapsed = (perf_counter() - started) * 1000
        if response.status_code >= 400:
            error = _error_from_response(response)
            logger.warning(
                "%s %s -> %d %s: %s (%.1f ms)",
                method,
                url,
                response.status_code,
                error.code,
                error.message,
                elapsed,
            )
            raise error
        logger.info("%s %s -> %d (%.1f ms)", method, url, response.status_code, elapsed)
        return response

    async def health(self) -> HealthReport:
        return HealthReport.model_validate((await self._send("GET", "/health")).json())

    async def diagnostics(self) -> DiagnosticsReport:
        response = await self._send("GET", "/diagnostics")
        return DiagnosticsReport.model_validate(response.json())

    async def chat(self, request: ChatRequest) -> ChatResult:
        response = await self._send(
            "POST", "/chat", json=request.model_dump(mode="json")
        )
        return ChatResult.model_validate(response.json())

    async def chat_stream(self, request: ChatRequest) -> AsyncIterator[ChatStreamEvent]:
        """Start a streamed turn as SSE frames and yield its events (B6).

        Pre-flight failures (an invalid request, a provider that cannot stream)
        arrive as a normal HTTP error and raise here, before any event; a
        failure after the stream opened arrives as an ``error`` event which is
        mapped back to the typed exception while iterating.
        """
        started = perf_counter()
        http_request = self._client.build_request(
            "POST", "/chat/stream", json=request.model_dump(mode="json")
        )
        try:
            response = await self._client.send(http_request, stream=True)
        except httpx.HTTPError as exc:
            elapsed = (perf_counter() - started) * 1000
            logger.error("POST /chat/stream failed after %.1f ms: %s", elapsed, exc)
            raise TransportError(
                f"Cannot reach the assistant API at {self._socket_path}: {exc} (EC-10)."
            ) from exc
        if response.status_code >= 400:
            await response.aread()
            await response.aclose()
            error = _error_from_response(response)
            logger.warning(
                "POST /chat/stream -> %d %s: %s",
                response.status_code,
                error.code,
                error.message,
            )
            raise error
        return self._read_stream(response, started)

    async def _read_stream(
        self, response: httpx.Response, started: float
    ) -> AsyncIterator[ChatStreamEvent]:
        try:
            async for line in response.aiter_lines():
                payload = line.strip()
                if not payload:
                    continue
                if payload.startswith("data:"):
                    payload = payload[len("data:") :].strip()
                if not payload:
                    continue
                event = _stream_event(payload)
                if event.type is StreamEventType.error and event.error is not None:
                    raise _error_from_envelope(event.error.code, event.error.message)
                yield event
        finally:
            await response.aclose()
            elapsed = (perf_counter() - started) * 1000
            logger.info(
                "POST /chat/stream -> %d (%.1f ms)", response.status_code, elapsed
            )

    async def create_chat(self, persona_id: str) -> Chat:
        response = await self._send("POST", "/chats", json={"persona_id": persona_id})
        return Chat.model_validate(response.json())

    async def list_chats(self) -> list[Chat]:
        response = await self._send("GET", "/chats")
        return [Chat.model_validate(item) for item in response.json()]

    async def get_history(self, chat_id: str, limit: int = 50) -> list[StoredMessage]:
        response = await self._send(
            "GET", f"/chats/{chat_id}/messages", params={"limit": limit}
        )
        return [StoredMessage.model_validate(item) for item in response.json()]

    async def delete_chat(self, chat_id: str) -> None:
        await self._send("DELETE", f"/chats/{chat_id}")

    async def list_personas(self) -> list[Persona]:
        response = await self._send("GET", "/personas")
        return [Persona.model_validate(item) for item in response.json()]

    async def get_persona(self, persona_id: str) -> Persona:
        response = await self._send("GET", f"/personas/{persona_id}")
        return Persona.model_validate(response.json())

    async def save_persona(self, persona: Persona) -> Persona:
        response = await self._send(
            "PUT", f"/personas/{persona.id}", json=persona.model_dump(mode="json")
        )
        return Persona.model_validate(response.json())

    async def delete_persona(self, persona_id: str) -> None:
        await self._send("DELETE", f"/personas/{persona_id}")

    async def list_memories(self, persona_id: str | None = None) -> list[MemoryEntry]:
        params = {"persona_id": persona_id} if persona_id is not None else None
        response = await self._send("GET", "/memories", params=params)
        return [MemoryEntry.model_validate(item) for item in response.json()]

    async def remember(self, text: str, persona_id: str | None = None) -> MemoryEntry:
        response = await self._send(
            "POST", "/memories", json={"text": text, "persona_id": persona_id}
        )
        return MemoryEntry.model_validate(response.json())

    async def delete_memory(self, memory_id: str) -> None:
        await self._send("DELETE", f"/memories/{memory_id}")


def _default_socket_path() -> Path:
    """Resolve the server's default socket lazily (keeps the import light)."""
    from assistant.adapters.fastapi.server import default_socket_path

    return default_socket_path()


def _stream_event(payload: str) -> ChatStreamEvent:
    """Parse one SSE frame body; an unreadable frame is a provider error."""
    try:
        return ChatStreamEvent.model_validate(json.loads(payload))
    except ValueError as exc:
        raise InvalidProviderResponse(
            "The assistant API streamed an event that is not valid JSON."
        ) from exc


def _error_from_envelope(code: str, message: str) -> AssistantError:
    """Rebuild the typed error a ``{code, message}`` envelope describes."""
    exception_type = _EXCEPTION_BY_CODE.get(code)
    if exception_type is None:
        return AssistantError(message, code=code)
    return exception_type(message)


def _error_from_response(response: httpx.Response) -> AssistantError:
    """Rebuild the typed error the server reported in the shared envelope."""
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    code = str(payload.get("code") or "assistant_error")
    message = str(
        payload.get("message") or f"The API returned HTTP {response.status_code}."
    )
    return _error_from_envelope(code, message)


__all__ = ["AssistantClient", "ClientAdapter"]
