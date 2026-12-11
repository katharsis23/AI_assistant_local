"""Thin adapter over the RAG library (retrieval only).

The RAG library is imported in-process and never called over HTTP. Its
``SearchResult`` objects are mapped to :class:`RetrievedChunk` here, and
synchronous calls are wrapped in ``asyncio.to_thread`` (``CLASS_DIAGRAM.md``
§8; ``docs/architecture/RAG_EDIT_PLAN.md``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from assistant.config.settings import Settings
from assistant.memory.protocol import Retriever
from assistant.models import RetrievedChunk

_PENDING = (
    "RagRetriever.{} is pending the RAG library changes "
    "(docs/architecture/RAG_EDIT_PLAN.md)."
)


class RagRetriever(Retriever):
    """Adapter between the assistant and the RAG library (skeleton)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def retrieve(
        self,
        query: str,
        top_k: int = 5,
        filters: Mapping[str, Any] | None = None,
    ) -> list[RetrievedChunk]:
        raise NotImplementedError(_PENDING.format("retrieve"))

    async def index_text(
        self,
        doc_id: str,
        text: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        raise NotImplementedError(_PENDING.format("index_text"))

    async def delete(self, doc_ids: Sequence[str]) -> None:
        raise NotImplementedError(_PENDING.format("delete"))

    async def delete_where(self, filters: Mapping[str, Any]) -> None:
        raise NotImplementedError(_PENDING.format("delete_where"))
