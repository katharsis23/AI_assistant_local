"""Application-level persistence operations over a ``DatabaseProvider``.

The controller exposes use cases to the core; it never issues backend-specific
SQL (``PERSISTENCE.md``).
"""

from __future__ import annotations

from assistant.errors import InvalidRequest, NotFound
from assistant.models import (
    RESERVED_PERSONA_IDS,
    Chat,
    ChatState,
    MemoryEntry,
    Message,
    Persona,
    StoredMessage,
)
from assistant.persistence.protocol import DatabaseProvider


def _reject_reserved_persona_id(persona_id: str | None, *, subject: str) -> None:
    """Refuse a persona id that belongs to an internal memory scope (A5)."""
    if persona_id is not None and persona_id in RESERVED_PERSONA_IDS:
        raise InvalidRequest(
            f"{subject} cannot use the reserved persona id {persona_id!r}; it is "
            "reserved for internal memory scopes."
        )


class DatabaseController:
    """
    Thin use-case layer between the core and a persistence provider.
    The main difference between this and the provider is that the controller may
    implement security, validation and be a wrapper for multiple providers (e.g. SQL + vector DB).

    Though in MVP dont focus on these additional stuff, just make a simple wrapper.
    Keep in mind Controller must not use specific DATABASE API, use Interface (protocol) instead.
    """

    def __init__(self, provider: DatabaseProvider) -> None:
        self._provider = provider

    async def init_schema(self) -> None:
        """Create or migrate the store so it matches this build.

        Startup calls this before any use case runs (ADR-024); the core never
        reaches the provider for it, so a different backend only has to honour
        the protocol method.
        """
        await self._provider.init_schema()

    async def load_chat_state(self, chat_id: str, limit: int) -> ChatState:
        chat = await self._provider.get_chat(chat_id)
        if chat is None:
            raise NotFound(f"Chat {chat_id!r} was not found.")
        persona = await self.get_persona(chat.persona_id)
        history = await self._provider.get_messages(chat_id, limit=limit)
        return ChatState(chat=chat, persona=persona, history=history)

    async def create_chat(self, persona_id: str) -> Chat:
        persona = await self.get_persona(persona_id)
        return await self._provider.create_chat(persona.id)

    async def list_chats(self) -> list[Chat]:
        return await self._provider.list_chats()

    async def append_message(self, chat_id: str, message: Message) -> StoredMessage:
        if not message.content and not message.tool_calls:
            raise InvalidRequest("A message must contain text or tool calls.")
        return await self._provider.add_message(chat_id, message)

    async def get_history(self, chat_id: str, limit: int) -> list[StoredMessage]:
        return await self._provider.get_messages(chat_id, limit=limit)

    async def delete_chat(self, chat_id: str) -> None:
        await self._provider.delete_chat(chat_id)

    async def get_persona(self, persona_id: str) -> Persona:
        persona = await self._provider.get_persona(persona_id)
        if persona is None:
            raise NotFound(f"Persona {persona_id!r} was not found.")
        return persona

    async def list_personas(self) -> list[Persona]:
        return await self._provider.list_personas()

    async def save_persona(self, persona: Persona) -> Persona:
        _reject_reserved_persona_id(persona.id, subject="A persona")
        return await self._provider.upsert_persona(persona)

    async def ensure_persona(self, persona: Persona) -> Persona:
        """Insert ``persona`` only when its id is still unknown (idempotent seed).

        Startup calls this for the built-in persona. An existing row is returned
        untouched, so a user edit survives every restart (EC-08) and two
        parallel starts cannot duplicate it (``id`` is the primary key).
        """
        _reject_reserved_persona_id(persona.id, subject="A persona")
        existing = await self._provider.get_persona(persona.id)
        if existing is not None:
            return existing
        return await self._provider.upsert_persona(persona)

    async def delete_persona(self, persona_id: str) -> None:
        await self._provider.delete_persona(persona_id)

    async def list_memory_entries(
        self, persona_id: str | None = None
    ) -> list[MemoryEntry]:
        return await self._provider.list_memory_entries(persona_id)

    async def save_memory_entry(self, entry: MemoryEntry) -> MemoryEntry:
        _reject_reserved_persona_id(entry.persona_id, subject="A memory entry")
        return await self._provider.upsert_memory_entry(entry)

    async def delete_memory_entry(self, memory_id: str) -> None:
        await self._provider.delete_memory_entry(memory_id)

    async def audit_reserved_scopes(self) -> list[str]:
        """Report stored records that use a reserved persona id (A5).

        Rows written before reserved ids were rejected are never deleted here:
        the caller gets one finding per offending record to warn the operator,
        and the explicit choice (rename or delete) stays with the user. No
        record content is included, only ids.
        """
        findings: list[str] = []
        for persona in await self._provider.list_personas():
            if persona.id in RESERVED_PERSONA_IDS:
                findings.append(
                    f"persona id {persona.id!r} is reserved for internal memory "
                    "scopes; the stored persona was left in place"
                )
        for entry in await self._provider.list_memory_entries():
            if entry.persona_id in RESERVED_PERSONA_IDS:
                findings.append(
                    f"memory entry {entry.id!r} is scoped to the reserved "
                    f"persona id {entry.persona_id!r}; the stored entry was left "
                    "in place"
                )
        return findings
