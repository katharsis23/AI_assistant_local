"""Qt/QML bridge: the single ``QObject`` exposed to QML as ``backend``.

This module (with :mod:`assistant.adapters.qt.app`) is the only place allowed to
import Qt. Every slot is synchronous from QML's point of view: it schedules one
coroutine on the qasync loop, and that coroutine emits exactly one result signal
or one ``errorOccurred`` signal. Payloads are validated Pydantic DTOs serialised
to JSON with ``model_dump_json`` — no ad-hoc dicts cross the boundary (ADR-023).

Incoming QML JSON is validated back into a DTO; malformed input becomes
``invalid_request`` and is never forwarded as an unvalidated dict.

Design: ``docs/architecture/QT_CLIENT.md`` §4, §6.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Coroutine, Sequence
from typing import Any

from pydantic import BaseModel, ValidationError
from PySide6.QtCore import QObject, Signal, Slot

from assistant.adapters.qt.client import AssistantClient
from assistant.api import (
    ChatRequest,
    CreateChatRequest,
    ErrorResponse,
    Persona,
    RememberRequest,
    StoredMessage,
)
from assistant.errors import AssistantError, InvalidRequest

logger = logging.getLogger(__name__)

# A signal payload is the JSON string of one DTO or a JSON array of DTOs.
Payload = BaseModel | Sequence[BaseModel]


def _parse[ModelT: BaseModel](model: type[ModelT], payload: str) -> ModelT:
    """Validate a QML string back into a DTO; bad input is a request error."""
    try:
        return model.model_validate_json(payload)
    except ValidationError as exc:
        raise InvalidRequest(f"Invalid {model.__name__} payload.") from exc


def _dump(dto: Payload) -> str:
    """Serialise one DTO, or a list of them, to the JSON string QML expects."""
    if isinstance(dto, BaseModel):
        return dto.model_dump_json()
    return json.dumps([item.model_dump(mode="json") for item in dto])


def _error_payload(error: AssistantError) -> str:
    """Render one typed error as the shared ``ErrorResponse`` JSON envelope."""
    return ErrorResponse(code=error.code, message=error.message).model_dump_json()


class QmlBridge(QObject):
    """Expose the assistant API to QML as slots and JSON-string signals."""

    healthReady = Signal(str)
    chatsLoaded = Signal(str)
    personasLoaded = Signal(str)
    chatCreated = Signal(str)
    chatDeleted = Signal(str)
    historyLoaded = Signal(str, str)
    messageReady = Signal(str)
    personaLoaded = Signal(str)
    personaSaved = Signal(str)
    personaDeleted = Signal(str)
    memoriesLoaded = Signal(str)
    memorySaved = Signal(str)
    memoryDeleted = Signal(str)
    errorOccurred = Signal(str)

    def __init__(self, client: AssistantClient, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._client = client
        self._tasks: set[asyncio.Task[None]] = set()
        self._locks: dict[str, asyncio.Lock] = {}

    # -- scheduling helpers --------------------------------------------------

    def _launch(self, coro: Coroutine[Any, Any, None]) -> None:
        """Schedule a coroutine on the running qasync loop and keep it alive."""
        loop = asyncio.get_event_loop()
        task = loop.create_task(self._protect(coro))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _protect(self, coro: Coroutine[Any, Any, None]) -> None:
        """Await an operation and turn any failure into ``errorOccurred``."""
        try:
            await coro
        except AssistantError as exc:
            self.errorOccurred.emit(_error_payload(exc))
        except Exception:  # never leak a traceback into QML (EC-02)
            logger.exception("A Qt bridge operation failed")
            message = "The operation failed unexpectedly."
            self.errorOccurred.emit(_error_payload(AssistantError(message)))

    def _emit(self, signal: Any, dto: Payload) -> None:
        """Emit one DTO (or list of DTOs) as a JSON string on ``signal``."""
        signal.emit(_dump(dto))

    def _lock_for(self, chat_id: str) -> asyncio.Lock:
        """Serialise mutations of the same chat (overlapping turns never mix)."""
        lock = self._locks.get(chat_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[chat_id] = lock
        return lock

    # -- chat ----------------------------------------------------------------

    @Slot()
    def health(self) -> None:
        self._launch(self._health())

    async def _health(self) -> None:
        self._emit(self.healthReady, await self._client.health())

    @Slot(str, str, str)
    def sendMessage(self, chat_id: str, persona_id: str, text: str) -> None:
        self._launch(self._send_message(chat_id, persona_id, text))

    async def _send_message(self, chat_id: str, persona_id: str, text: str) -> None:
        request = ChatRequest(chat_id=chat_id, persona_id=persona_id, text=text)
        async with self._lock_for(chat_id):
            result = await self._client.chat(request)
        self._emit(self.messageReady, result)

    @Slot(str)
    def createChat(self, persona_id: str) -> None:
        self._launch(self._create_chat(persona_id))

    async def _create_chat(self, persona_id: str) -> None:
        request = CreateChatRequest(persona_id=persona_id)
        self._emit(self.chatCreated, await self._client.create_chat(request))

    @Slot()
    def listChats(self) -> None:
        self._launch(self._list_chats())

    async def _list_chats(self) -> None:
        self._emit(self.chatsLoaded, await self._client.list_chats())

    @Slot(str, int)
    def loadHistory(self, chat_id: str, limit: int) -> None:
        self._launch(self._load_history(chat_id, limit))

    async def _load_history(self, chat_id: str, limit: int) -> None:
        messages: list[StoredMessage] = await self._client.get_history(chat_id, limit)
        self.historyLoaded.emit(chat_id, _dump(messages))

    @Slot(str)
    def deleteChat(self, chat_id: str) -> None:
        self._launch(self._delete_chat(chat_id))

    async def _delete_chat(self, chat_id: str) -> None:
        await self._client.delete_chat(chat_id)
        self.chatDeleted.emit(chat_id)

    # -- personas ------------------------------------------------------------

    @Slot()
    def listPersonas(self) -> None:
        self._launch(self._list_personas())

    async def _list_personas(self) -> None:
        self._emit(self.personasLoaded, await self._client.list_personas())

    @Slot(str)
    def getPersona(self, persona_id: str) -> None:
        self._launch(self._get_persona(persona_id))

    async def _get_persona(self, persona_id: str) -> None:
        self._emit(self.personaLoaded, await self._client.get_persona(persona_id))

    @Slot(str)
    def savePersona(self, persona_json: str) -> None:
        self._launch(self._save_persona(persona_json))

    async def _save_persona(self, persona_json: str) -> None:
        persona = _parse(Persona, persona_json)
        self._emit(self.personaSaved, await self._client.save_persona(persona))

    @Slot(str)
    def deletePersona(self, persona_id: str) -> None:
        self._launch(self._delete_persona(persona_id))

    async def _delete_persona(self, persona_id: str) -> None:
        await self._client.delete_persona(persona_id)
        self.personaDeleted.emit(persona_id)

    # -- memory --------------------------------------------------------------

    @Slot(str)
    def listMemories(self, persona_id: str) -> None:
        self._launch(self._list_memories(persona_id or None))

    async def _list_memories(self, persona_id: str | None) -> None:
        self._emit(self.memoriesLoaded, await self._client.list_memories(persona_id))

    @Slot(str, str)
    def remember(self, text: str, persona_id: str) -> None:
        self._launch(self._remember(text, persona_id or None))

    async def _remember(self, text: str, persona_id: str | None) -> None:
        request = RememberRequest(text=text, persona_id=persona_id)
        self._emit(self.memorySaved, await self._client.remember(request))

    @Slot(str)
    def deleteMemory(self, memory_id: str) -> None:
        self._launch(self._delete_memory(memory_id))

    async def _delete_memory(self, memory_id: str) -> None:
        await self._client.delete_memory(memory_id)
        self.memoryDeleted.emit(memory_id)
