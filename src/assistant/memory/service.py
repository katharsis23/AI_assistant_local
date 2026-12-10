"""Memory policy: hybrid explicit facts + dialogue turns over one index.

Retrieved text is data, never instructions (EC-13). Explicit facts are global
or persona-scoped; dialogue turns are filtered by ``persona_id``
(``MEMORY.md``).
"""

from __future__ import annotations

from uuid import uuid4

from assistant.config.settings import RagSettings
from assistant.memory.protocol import Retriever
from assistant.models import MemoryEntry, RetrievedChunk, StoredMessage


class MemoryService:
    """Orchestrates recall/index/delete against a retrieval-only backend."""

    def __init__(self, retriever: Retriever, settings: RagSettings) -> None:
        self._retriever = retriever
        self._settings = settings

    async def recall_facts(self, query: str, persona_id: str) -> list[RetrievedChunk]:
        return await self._retriever.retrieve(
            query,
            top_k=self._settings.top_k,
            filters={"kind": "fact", "persona_id": persona_id},
        )

    async def recall_dialogue(
        self, query: str, persona_id: str
    ) -> list[RetrievedChunk]:
        return await self._retriever.retrieve(
            query,
            top_k=self._settings.top_k,
            filters={"kind": "turn", "persona_id": persona_id},
        )

    async def index_turn(
        self,
        chat_id: str,
        persona_id: str,
        user_msg: StoredMessage,
        assistant_msg: StoredMessage,
    ) -> None:
        doc_id = f"turn:{user_msg.id}:{assistant_msg.id}"
        text = (
            f"user: {user_msg.message.content}\n"
            f"assistant: {assistant_msg.message.content}"
        )
        metadata = {
            "kind": "turn",
            "chat_id": chat_id,
            "persona_id": persona_id,
            "message_id": user_msg.id,
        }
        await self._retriever.index_text(doc_id, text, metadata)

    async def remember_fact(
        self, text: str, persona_id: str | None = None
    ) -> MemoryEntry:
        entry = MemoryEntry(id=f"fact-{uuid4().hex}", persona_id=persona_id, text=text)
        await self._retriever.index_text(
            doc_id=entry.id,
            text=text,
            metadata={"kind": "fact", "persona_id": persona_id},
        )
        return entry

    async def delete_memory(self, memory_id: str) -> None:
        await self._retriever.delete([memory_id])

    async def purge_chat(self, chat_id: str) -> None:
        await self._retriever.delete_where({"chat_id": chat_id})
