"""Memory policy: hybrid explicit facts + dialogue turns over one index.

Retrieved text is data, never instructions (EC-13). Explicit facts are global
or persona-scoped; dialogue turns are filtered by ``persona_id``
(``MEMORY.md``).
"""

from __future__ import annotations

from uuid import uuid4

from assistant.config.settings import RagSettings
from assistant.errors import InvalidRequest
from assistant.logging import get_logger
from assistant.memory.protocol import Retriever
from assistant.models import (
    GLOBAL_PERSONA_SCOPE,
    RESERVED_PERSONA_IDS,
    MemoryEntry,
    RetrievedChunk,
    StoredMessage,
)

logger = get_logger("retriever")


class MemoryService:
    """Orchestrates recall/index/delete against a retrieval-only backend."""

    def __init__(self, retriever: Retriever, settings: RagSettings) -> None:
        self._retriever = retriever
        self._settings = settings

    async def recall_facts(self, query: str, persona_id: str) -> list[RetrievedChunk]:
        """Recall persona-scoped facts plus global facts, scoped first.

        Global facts live under :data:`GLOBAL_PERSONA_SCOPE` because the backend
        drops ``None`` tag values. Two equality-filtered queries keep recall
        exact (EC-14): another persona's facts can never leak in.
        """
        logger.debug(
            "recall facts persona=%s query_chars=%d top_k=%d",
            persona_id,
            len(query),
            self._settings.top_k,
        )
        scoped = await self._retriever.retrieve(
            query,
            top_k=self._settings.top_k,
            filters={"kind": "fact", "persona_id": persona_id},
        )
        global_facts = await self._retriever.retrieve(
            query,
            top_k=self._settings.top_k,
            filters={"kind": "fact", "persona_id": GLOBAL_PERSONA_SCOPE},
        )
        return _dedupe_by_id(scoped, global_facts)

    async def recall_dialogue(
        self, query: str, persona_id: str
    ) -> list[RetrievedChunk]:
        logger.debug(
            "recall dialogue persona=%s query_chars=%d top_k=%d",
            persona_id,
            len(query),
            self._settings.top_k,
        )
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
        logger.debug(
            "index turn chat=%s persona=%s chars=%d", chat_id, persona_id, len(text)
        )
        try:
            await self._retriever.index_text(doc_id, text, metadata)
        except Exception:
            logger.exception(
                "index turn failed chat=%s persona=%s", chat_id, persona_id
            )
            raise

    async def remember_fact(
        self, text: str, persona_id: str | None = None
    ) -> MemoryEntry:
        if persona_id is not None and persona_id in RESERVED_PERSONA_IDS:
            # A reserved id is the global scope itself: allowing it here would
            # write a "persona" fact into the global scope (A5).
            raise InvalidRequest(
                f"Persona id {persona_id!r} is reserved for internal memory scopes."
            )
        entry = MemoryEntry(id=f"fact-{uuid4().hex}", persona_id=persona_id, text=text)
        scope = GLOBAL_PERSONA_SCOPE if persona_id is None else persona_id
        logger.info(
            "remember fact persona=%s scope=%s chars=%d", persona_id, scope, len(text)
        )
        await self._retriever.index_text(
            doc_id=entry.id,
            text=text,
            metadata={"kind": "fact", "persona_id": scope},
        )
        return entry

    async def delete_memory(self, memory_id: str) -> None:
        logger.debug("delete memory id=%s", memory_id)
        await self._retriever.delete([memory_id])

    async def purge_chat(self, chat_id: str) -> None:
        logger.info("purging the memory index for chat=%s", chat_id)
        await self._retriever.delete_where({"chat_id": chat_id})


def _dedupe_by_id(
    first: list[RetrievedChunk], second: list[RetrievedChunk]
) -> list[RetrievedChunk]:
    """Merge two ranked lists, keeping the first occurrence of each id."""
    seen = {chunk.id for chunk in first}
    merged = list(first)
    for chunk in second:
        if chunk.id not in seen:
            seen.add(chunk.id)
            merged.append(chunk)
    return merged
