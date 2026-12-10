"""Test doubles for replaceable providers (``CLASS_DIAGRAM.md`` §7/§10)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import uuid4

from pydantic import BaseModel

from assistant.llm.protocol import LLMCapabilities, LLMRequest, LLMResponse
from assistant.models import (
    Chat,
    MemoryEntry,
    Message,
    Persona,
    RetrievedChunk,
    Role,
    StoredMessage,
)
from assistant.tools.protocol import ToolResult


class FakeLLMProvider:
    """Returns a fixed reply and records the requests it receives."""

    def __init__(self, reply: str = "hello") -> None:
        self.reply = reply
        self.requests: list[LLMRequest] = []

    @property
    def capabilities(self) -> LLMCapabilities:
        return LLMCapabilities(tool_calling=False)

    async def generate(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        return LLMResponse(message=Message(role=Role.assistant, content=self.reply))

    async def aclose(self) -> None:
        return None


class InMemoryDatabase:
    """Dict-backed ``DatabaseProvider`` for fast, isolated tests."""

    def __init__(self) -> None:
        self.personas: dict[str, Persona] = {}
        self.chats: dict[str, Chat] = {}
        self.messages: dict[str, list[StoredMessage]] = {}
        self.memories: dict[str, MemoryEntry] = {}

    async def init_schema(self) -> None:
        return None

    async def get_persona(self, persona_id: str) -> Persona | None:
        return self.personas.get(persona_id)

    async def list_personas(self) -> list[Persona]:
        return list(self.personas.values())

    async def upsert_persona(self, persona: Persona) -> Persona:
        self.personas[persona.id] = persona
        return persona

    async def delete_persona(self, persona_id: str) -> None:
        self.personas.pop(persona_id, None)

    async def create_chat(self, persona_id: str) -> Chat:
        chat = Chat(id=uuid4().hex, persona_id=persona_id)
        self.chats[chat.id] = chat
        self.messages[chat.id] = []
        return chat

    async def get_chat(self, chat_id: str) -> Chat | None:
        return self.chats.get(chat_id)

    async def list_chats(self) -> list[Chat]:
        return list(self.chats.values())

    async def add_message(self, chat_id: str, message: Message) -> StoredMessage:
        stored = StoredMessage(id=uuid4().hex, chat_id=chat_id, message=message)
        self.messages.setdefault(chat_id, []).append(stored)
        return stored

    async def get_messages(self, chat_id: str, limit: int = 50) -> list[StoredMessage]:
        return self.messages.get(chat_id, [])[-limit:]

    async def delete_chat(self, chat_id: str) -> None:
        self.chats.pop(chat_id, None)
        self.messages.pop(chat_id, None)

    async def upsert_memory_entry(self, entry: MemoryEntry) -> MemoryEntry:
        self.memories[entry.id] = entry
        return entry

    async def list_memory_entries(
        self, persona_id: str | None = None
    ) -> list[MemoryEntry]:
        return [
            entry
            for entry in self.memories.values()
            if persona_id is None or entry.persona_id == persona_id
        ]

    async def delete_memory_entry(self, memory_id: str) -> None:
        self.memories.pop(memory_id, None)

    async def aclose(self) -> None:
        return None


class InMemoryRetriever:
    """Dict-backed ``Retriever`` that supports simple metadata filtering."""

    def __init__(self) -> None:
        self.docs: dict[str, tuple[str, dict[str, Any]]] = {}

    async def retrieve(
        self,
        query: str,
        top_k: int = 5,
        filters: Mapping[str, Any] | None = None,
    ) -> list[RetrievedChunk]:
        results: list[RetrievedChunk] = []
        for doc_id, (text, metadata) in self.docs.items():
            if filters and any(metadata.get(k) != v for k, v in filters.items()):
                continue
            results.append(
                RetrievedChunk(id=doc_id, text=text, score=1.0, metadata=dict(metadata))
            )
        return results[:top_k]

    async def index_text(
        self,
        doc_id: str,
        text: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        self.docs[doc_id] = (text, dict(metadata or {}))

    async def delete(self, doc_ids: Sequence[str]) -> None:
        for doc_id in doc_ids:
            self.docs.pop(doc_id, None)

    async def delete_where(self, filters: Mapping[str, Any]) -> None:
        doomed = [
            doc_id
            for doc_id, (_, metadata) in self.docs.items()
            if all(metadata.get(k) == v for k, v in filters.items())
        ]
        for doc_id in doomed:
            del self.docs[doc_id]


class EchoArgs(BaseModel):
    text: str


class EchoTool:
    """Minimal tool used to exercise the registry/executor."""

    name = "echo"
    description = "Echo the given text."
    args_model = EchoArgs

    async def execute(self, args: BaseModel) -> ToolResult:
        assert isinstance(args, EchoArgs)
        return ToolResult(ok=True, output=args.text)
