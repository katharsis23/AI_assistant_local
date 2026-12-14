"""Retriever contract: retrieval only, never generation.

The assistant never calls the RAG library's answer pipeline
(``CLASS_DIAGRAM.md`` §5 and §8).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol, runtime_checkable

from assistant.models import RetrievedChunk


@runtime_checkable
class Retriever(Protocol):
    """Replaceable retrieval boundary over a vector index."""

    async def retrieve(
        self,
        query: str,
        top_k: int = 5,
        filters: Mapping[str, Any] | None = None,
    ) -> list[RetrievedChunk]: ...

    async def index_text(
        self,
        doc_id: str,
        text: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> None: ...

    async def delete(self, doc_ids: Sequence[str]) -> None: ...

    async def delete_where(self, filters: Mapping[str, Any]) -> None: ...

    async def aclose(self) -> None:
        """Release any resources held by the retriever (no-op by default)."""
        ...
