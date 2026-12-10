"""SQLite database provider (skeleton).

TODO(CLASS_DIAGRAM §12 step 2): implement the schema, migrations
(``PRAGMA user_version``) and CRUD in a later TDD slice. The core must never
see SQL; this module is the only place that knows the storage engine.
"""

from __future__ import annotations

from assistant.config.settings import Settings
from assistant.models import Chat, MemoryEntry, Message, Persona, StoredMessage
from assistant.persistence.protocol import DatabaseProvider

_PENDING = "SQLiteProvider.{} is pending (CLASS_DIAGRAM §12 step 2)."


class SQLiteProvider(DatabaseProvider):
    """
    Default and only MVP database provider; behaviour is a later slice.
    Default Low Level methods that incapsulates SQLite API to contracts
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def init_schema(self) -> None:
        raise NotImplementedError(_PENDING.format("init_schema"))

    async def get_persona(self, persona_id: str) -> Persona | None:
        raise NotImplementedError(_PENDING.format("get_persona"))

    async def list_personas(self) -> list[Persona]:
        raise NotImplementedError(_PENDING.format("list_personas"))

    async def upsert_persona(self, persona: Persona) -> Persona:
        raise NotImplementedError(_PENDING.format("upsert_persona"))

    async def delete_persona(self, persona_id: str) -> None:
        raise NotImplementedError(_PENDING.format("delete_persona"))

    async def create_chat(self, persona_id: str) -> Chat:
        raise NotImplementedError(_PENDING.format("create_chat"))

    async def get_chat(self, chat_id: str) -> Chat | None:
        raise NotImplementedError(_PENDING.format("get_chat"))

    async def list_chats(self) -> list[Chat]:
        raise NotImplementedError(_PENDING.format("list_chats"))

    async def add_message(self, chat_id: str, message: Message) -> StoredMessage:
        raise NotImplementedError(_PENDING.format("add_message"))

    async def get_messages(self, chat_id: str, limit: int = 50) -> list[StoredMessage]:
        raise NotImplementedError(_PENDING.format("get_messages"))

    async def delete_chat(self, chat_id: str) -> None:
        raise NotImplementedError(_PENDING.format("delete_chat"))

    async def upsert_memory_entry(self, entry: MemoryEntry) -> MemoryEntry:
        raise NotImplementedError(_PENDING.format("upsert_memory_entry"))

    async def list_memory_entries(
        self, persona_id: str | None = None
    ) -> list[MemoryEntry]:
        raise NotImplementedError(_PENDING.format("list_memory_entries"))

    async def delete_memory_entry(self, memory_id: str) -> None:
        raise NotImplementedError(_PENDING.format("delete_memory_entry"))

    async def aclose(self) -> None:
        return None
