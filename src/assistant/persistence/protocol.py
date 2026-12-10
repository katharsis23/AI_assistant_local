"""Database provider contract (``CLASS_DIAGRAM.md`` §5).

All lifecycle methods are ``async`` per ADR-009 (async-first). §5 names the
closer ``close()``; ``aclose()`` is used here to keep every provider method
awaitable.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from assistant.models import Chat, MemoryEntry, Message, Persona, StoredMessage


@runtime_checkable
class DatabaseProvider(Protocol):
    """Replaceable persistence boundary; the provider owns backend details."""

    async def init_schema(self) -> None: ...

    async def get_persona(self, persona_id: str) -> Persona | None: ...

    async def list_personas(self) -> list[Persona]: ...

    async def upsert_persona(self, persona: Persona) -> Persona: ...

    async def delete_persona(self, persona_id: str) -> None: ...

    async def create_chat(self, persona_id: str) -> Chat: ...

    async def get_chat(self, chat_id: str) -> Chat | None: ...

    async def list_chats(self) -> list[Chat]: ...

    async def add_message(self, chat_id: str, message: Message) -> StoredMessage: ...

    async def get_messages(
        self, chat_id: str, limit: int = 50
    ) -> list[StoredMessage]: ...

    async def delete_chat(self, chat_id: str) -> None: ...

    async def upsert_memory_entry(self, entry: MemoryEntry) -> MemoryEntry: ...

    async def list_memory_entries(
        self, persona_id: str | None = None
    ) -> list[MemoryEntry]: ...

    async def delete_memory_entry(self, memory_id: str) -> None: ...

    async def aclose(self) -> None: ...
