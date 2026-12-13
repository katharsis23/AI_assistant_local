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
from assistant.logging import get_logger
from assistant.memory.protocol import Retriever
from assistant.models import RetrievedChunk

logger = get_logger("retriever")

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
        raise _pending("retrieve")

    async def index_text(
        self,
        doc_id: str,
        text: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        raise _pending("index_text")

    async def delete(self, doc_ids: Sequence[str]) -> None:
        raise _pending("delete")

    async def delete_where(self, filters: Mapping[str, Any]) -> None:
        raise _pending("delete_where")


def _pending(method: str) -> NotImplementedError:
    """Log the call site before surfacing the unimplemented adapter."""
    logger.error("retriever.%s is not implemented yet (RAG_EDIT_PLAN.md)", method)
    return NotImplementedError(_PENDING.format(method))
