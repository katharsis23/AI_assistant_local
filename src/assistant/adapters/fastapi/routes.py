"""HTTP routes: transport DTO in, facade call, DTO out.

Nothing in this module orchestrates: an endpoint validates its DTO and delegates
to one :class:`~assistant.api.Assistant` method (``TRANSPORT_UI.md``). Domain
errors propagate untouched and are translated centrally by
``http_errors.install_error_handlers``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import StreamingResponse

from assistant.adapters.fastapi.http_errors import INTERNAL_ERROR_CODE
from assistant.api import (
    Assistant,
    AssistantError,
    Chat,
    ChatRequest,
    ChatResult,
    ChatStreamEvent,
    ConfigError,
    CreateChatRequest,
    DiagnosticsReport,
    ErrorResponse,
    HealthReport,
    InvalidRequest,
    MemoryEntry,
    Persona,
    RememberRequest,
    StoredMessage,
    StreamEventType,
)
from assistant.logging import get_logger

router = APIRouter()
logger = get_logger("server")


def get_assistant(request: Request) -> Assistant:
    """Return the facade published by the lifespan.

    A typed ``config_error`` is raised instead of an ``AttributeError`` when a
    request arrives before startup finished (``EDGE_CASES.md`` EC-02).
    """
    assistant = getattr(request.app.state, "assistant", None)
    if not isinstance(assistant, Assistant):
        raise ConfigError("The assistant is not initialised; startup did not finish.")
    return assistant


AssistantDep = Annotated[Assistant, Depends(get_assistant)]


@router.get("/health", response_model=HealthReport, tags=["system"])
async def health(assistant: AssistantDep) -> HealthReport:
    """Report provider status without ever failing (degradation is data)."""
    return await assistant.health()


@router.get("/diagnostics", response_model=DiagnosticsReport, tags=["system"])
async def diagnostics(assistant: AssistantDep) -> DiagnosticsReport:
    """Show the effective configuration; secrets are never included (B2)."""
    return assistant.diagnostics()


@router.post("/chat", response_model=ChatResult, tags=["chat"])
async def chat(body: ChatRequest, assistant: AssistantDep) -> ChatResult:
    """Run one turn of the pipeline."""
    return await assistant.chat(body)


@router.post("/chat/stream", tags=["chat"])
async def chat_stream(body: ChatRequest, assistant: AssistantDep) -> StreamingResponse:
    """Stream one turn as Server-Sent Events (B6).

    ``assistant.chat_stream`` raises a typed error before the first event when
    the request is invalid or the provider does not declare streaming, so those
    cases keep the normal HTTP status and ``{code, message}`` envelope. A
    failure after the stream opened cannot change the status any more; it is
    sent as an ``error`` event with the same envelope.
    """
    events = await assistant.chat_stream(body)
    return StreamingResponse(
        _sse_frames(events),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )


async def _sse_frames(events: AsyncIterator[ChatStreamEvent]) -> AsyncIterator[str]:
    """Render chat events as SSE frames, turning late failures into error ones."""
    try:
        async for event in events:
            yield _sse_frame(event)
    except AssistantError as exc:
        logger.warning(
            "chat stream failed after it started: %s: %s", exc.code, exc.message
        )
        yield _error_frame(exc.code, exc.message)
    except Exception as exc:  # unexpected: log the traceback, keep the envelope typed
        logger.exception("chat stream failed after it started")
        yield _error_frame(INTERNAL_ERROR_CODE, f"{type(exc).__name__}: {exc}")


def _error_frame(code: str, message: str) -> str:
    return _sse_frame(
        ChatStreamEvent(
            type=StreamEventType.error,
            error=ErrorResponse(code=code, message=message),
        )
    )


def _sse_frame(event: ChatStreamEvent) -> str:
    """One SSE frame; the JSON body carries the event type (B6)."""
    return f"data: {event.model_dump_json()}\n\n"


@router.post(
    "/chats",
    response_model=Chat,
    status_code=status.HTTP_201_CREATED,
    tags=["chats"],
)
async def create_chat(body: CreateChatRequest, assistant: AssistantDep) -> Chat:
    return await assistant.create_chat(body.persona_id)


@router.get("/chats", response_model=list[Chat], tags=["chats"])
async def list_chats(assistant: AssistantDep) -> list[Chat]:
    return await assistant.list_chats()


@router.get(
    "/chats/{chat_id}/messages",
    response_model=list[StoredMessage],
    tags=["chats"],
)
async def get_history(
    chat_id: str,
    assistant: AssistantDep,
    limit: Annotated[int, Query(ge=0, le=500)] = 50,
) -> list[StoredMessage]:
    return await assistant.get_history(chat_id, limit)


@router.delete(
    "/chats/{chat_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["chats"],
)
async def delete_chat(chat_id: str, assistant: AssistantDep) -> None:
    await assistant.delete_chat(chat_id)


@router.get("/personas", response_model=list[Persona], tags=["personas"])
async def list_personas(assistant: AssistantDep) -> list[Persona]:
    return await assistant.list_personas()


@router.get("/personas/{persona_id}", response_model=Persona, tags=["personas"])
async def get_persona(persona_id: str, assistant: AssistantDep) -> Persona:
    return await assistant.get_persona(persona_id)


@router.put("/personas/{persona_id}", response_model=Persona, tags=["personas"])
async def save_persona(
    persona_id: str, body: Persona, assistant: AssistantDep
) -> Persona:
    """Create or replace a persona; the path id is authoritative."""
    if body.id != persona_id:
        raise InvalidRequest(
            f"The body id {body.id!r} does not match the path id {persona_id!r}."
        )
    return await assistant.save_persona(body)


@router.delete(
    "/personas/{persona_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["personas"],
)
async def delete_persona(persona_id: str, assistant: AssistantDep) -> None:
    await assistant.delete_persona(persona_id)


@router.get("/memories", response_model=list[MemoryEntry], tags=["memory"])
async def list_memories(
    assistant: AssistantDep, persona_id: str | None = None
) -> list[MemoryEntry]:
    return await assistant.list_memories(persona_id)


@router.post(
    "/memories",
    response_model=MemoryEntry,
    status_code=status.HTTP_201_CREATED,
    tags=["memory"],
)
async def remember(body: RememberRequest, assistant: AssistantDep) -> MemoryEntry:
    """Store an explicit fact the user asked to remember."""
    return await assistant.remember(body.text, body.persona_id)


@router.delete(
    "/memories/{memory_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["memory"],
)
async def delete_memory(memory_id: str, assistant: AssistantDep) -> None:
    await assistant.delete_memory(memory_id)
