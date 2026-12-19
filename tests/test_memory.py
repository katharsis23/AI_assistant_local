"""Retrieval-only memory: policy, adapter and the real RAG library.

The policy is exercised with :class:`~tests.fakes.InMemoryRetriever`; the
adapter is checked against a scripted library double; the last test drives the
real ``documentation-helper`` package when it is importable, which proves the
in-process boundary, metadata filtering and deletion end to end
(``TODO.md`` §12 step 3).
"""

from __future__ import annotations

from importlib import metadata
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from assistant.config.settings import load_settings
from assistant.errors import ConfigError, InvalidRequest, MemoryIndexError
from assistant.memory.rag_adapter import RagBackendSettings, RagRetriever
from assistant.memory.service import GLOBAL_PERSONA_SCOPE, MemoryService
from assistant.models import Message, RetrievedChunk, Role, StoredMessage
from tests.fakes import InMemoryRetriever


def _memory(retriever: Any, top_k: int = 5) -> MemoryService:
    return MemoryService(
        retriever,
        load_settings(rag={"top_k": top_k}).rag,
    )


def _message(message_id: str, chat_id: str, role: Role, content: str) -> StoredMessage:
    return StoredMessage(
        id=message_id,
        chat_id=chat_id,
        message=Message(role=role, content=content),
    )


# =========================================================================
# Memory policy over the fake retriever
# =========================================================================


async def test_recall_facts_filters_by_kind_and_persona() -> None:
    retriever = InMemoryRetriever()
    await retriever.index_text(
        "fact-1", "likes tea", {"kind": "fact", "persona_id": "p1"}
    )
    await retriever.index_text(
        "fact-2", "likes tea", {"kind": "fact", "persona_id": "p2"}
    )
    await retriever.index_text(
        "turn-1", "likes tea", {"kind": "turn", "persona_id": "p1"}
    )

    results = await _memory(retriever).recall_facts("tea", "p1")

    assert [chunk.id for chunk in results] == ["fact-1"]


async def test_recall_facts_merges_scoped_and_global_without_leaking() -> None:
    retriever = InMemoryRetriever()
    service = _memory(retriever)
    scoped = await service.remember_fact("likes tea", "p1")
    shared = await service.remember_fact("likes tea")
    other = await service.remember_fact("likes tea", "p2")

    results = await service.recall_facts("tea", "p1")

    assert [chunk.id for chunk in results] == [scoped.id, shared.id]
    assert other.id not in {chunk.id for chunk in results}


async def test_recall_dialogue_filters_by_kind_and_persona() -> None:
    retriever = InMemoryRetriever()
    await retriever.index_text(
        "fact-1", "likes tea", {"kind": "fact", "persona_id": "p1"}
    )
    await retriever.index_text(
        "turn-1", "likes tea", {"kind": "turn", "persona_id": "p1"}
    )
    await retriever.index_text(
        "turn-2", "likes tea", {"kind": "turn", "persona_id": "p2"}
    )

    results = await _memory(retriever).recall_dialogue("tea", "p1")

    assert [chunk.id for chunk in results] == ["turn-1"]


async def test_index_turn_stores_the_metadata_and_the_transcript() -> None:
    retriever = InMemoryRetriever()
    user = _message("m1", "c1", Role.user, "I like green tea")
    answer = _message("m2", "c1", Role.assistant, "Noted")

    await _memory(retriever).index_turn("c1", "p1", user, answer)

    text, metadata = retriever.docs["turn:m1:m2"]
    assert text == "user: I like green tea\nassistant: Noted"
    assert metadata == {
        "kind": "turn",
        "chat_id": "c1",
        "persona_id": "p1",
        "message_id": "m1",
    }


async def test_remember_fact_is_global_when_no_persona_is_given() -> None:
    retriever = InMemoryRetriever()

    entry = await _memory(retriever).remember_fact("I like green tea")

    text, metadata = retriever.docs[entry.id]
    assert text == "I like green tea"
    # A ``None`` persona is indexed under the sentinel scope because the real
    # library drops ``None`` tags; the stored entry still reports ``None``.
    assert metadata["kind"] == "fact"
    assert metadata["persona_id"] == GLOBAL_PERSONA_SCOPE
    assert entry.persona_id is None


async def test_remember_fact_is_persona_scoped() -> None:
    retriever = InMemoryRetriever()

    entry = await _memory(retriever).remember_fact("I like green tea", "p1")

    assert retriever.docs[entry.id][1] == {"kind": "fact", "persona_id": "p1"}
    assert entry.persona_id == "p1"


async def test_delete_memory_removes_the_document() -> None:
    retriever = InMemoryRetriever()
    service = _memory(retriever)
    entry = await service.remember_fact("I like green tea")

    await service.delete_memory(entry.id)

    assert retriever.docs == {}
    assert await service.recall_facts("tea", "p1") == []


async def test_purge_chat_removes_only_that_chat() -> None:
    retriever = InMemoryRetriever()
    await retriever.index_text("turn-1", "one", {"kind": "turn", "chat_id": "c1"})
    await retriever.index_text("turn-2", "two", {"kind": "turn", "chat_id": "c2"})

    await _memory(retriever).purge_chat("c1")

    assert list(retriever.docs) == ["turn-2"]


# =========================================================================
# Adapter contract (scripted library double)
# =========================================================================


class FakeLibraryRetriever:
    """Scripted stand-in for ``documentation_helper.retrieval.RagRetriever``."""

    def __init__(self, results: list[Any] | None = None) -> None:
        self.results = list(results or [])
        self.retrieve_calls: list[dict[str, Any]] = []
        self.indexed: list[tuple[str, str, dict[str, Any] | None]] = []
        self.deleted: list[list[str]] = []
        self.deleted_where: list[dict[str, Any]] = []
        self.error: Exception | None = None
        self.closed = False

    async def retrieve(
        self,
        query: str,
        top_k: int = 5,
        filters: dict[str, Any] | None = None,
    ) -> list[Any]:
        self.retrieve_calls.append({"query": query, "top_k": top_k, "filters": filters})
        if self.error is not None:
            raise self.error
        return self.results

    async def index_text(
        self,
        doc_id: str,
        text: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if self.error is not None:
            raise self.error
        self.indexed.append((doc_id, text, metadata))

    async def delete(self, doc_ids: list[str]) -> None:
        if self.error is not None:
            raise self.error
        self.deleted.append(list(doc_ids))

    async def delete_where(self, filters: dict[str, Any]) -> None:
        if self.error is not None:
            raise self.error
        self.deleted_where.append(dict(filters))

    def close(self) -> None:
        self.closed = True


def _result(
    doc_id: str | None = "fact-1",
    chunk_id: str = "chunk-uuid",
    text: str = "likes tea",
    tags: dict[str, Any] | None = None,
    score: float = 0.25,
) -> SimpleNamespace:
    chunk = SimpleNamespace(
        doc_id=doc_id,
        chunk_id=chunk_id,
        text=text,
        tags=tags if tags is not None else {"kind": "fact", "persona_id": "p1"},
    )
    return SimpleNamespace(chunk=chunk, score=score)


async def test_adapter_maps_search_results_to_retrieved_chunks() -> None:
    library = FakeLibraryRetriever([_result()])
    adapter = RagRetriever(load_settings(), retriever=library)

    chunks = await adapter.retrieve("tea", top_k=3, filters={"kind": "fact"})

    assert chunks == [
        RetrievedChunk(
            id="fact-1",
            text="likes tea",
            score=0.25,
            metadata={"kind": "fact", "persona_id": "p1", "doc_id": "fact-1"},
        )
    ]
    assert library.retrieve_calls == [
        {"query": "tea", "top_k": 3, "filters": {"kind": "fact"}}
    ]


async def test_adapter_falls_back_to_the_chunk_id_without_a_doc_id() -> None:
    library = FakeLibraryRetriever([_result(doc_id=None, chunk_id="chunk-1")])

    chunks = await RagRetriever(load_settings(), retriever=library).retrieve("tea")

    assert chunks[0].id == "chunk-1"
    assert "doc_id" not in chunks[0].metadata


async def test_adapter_health_probe_never_touches_the_library() -> None:
    library = FakeLibraryRetriever()
    adapter = RagRetriever(load_settings(), retriever=library)

    assert await adapter.retrieve("__healthcheck__", top_k=0) == []
    assert library.retrieve_calls == []


async def test_adapter_forwards_indexing_and_deletion() -> None:
    library = FakeLibraryRetriever()
    adapter = RagRetriever(load_settings(), retriever=library)

    await adapter.index_text("fact-1", "likes tea", {"kind": "fact"})
    await adapter.delete(["fact-1"])
    await adapter.delete_where({"chat_id": "c1"})

    assert library.indexed == [("fact-1", "likes tea", {"kind": "fact"})]
    assert library.deleted == [["fact-1"]]
    assert library.deleted_where == [{"chat_id": "c1"}]


async def test_adapter_rejects_invalid_filters() -> None:
    library = FakeLibraryRetriever()
    library.error = ValueError("Unsupported filter key 'role'")
    adapter = RagRetriever(load_settings(), retriever=library)

    with pytest.raises(InvalidRequest, match="Invalid retrieval filter"):
        await adapter.retrieve("tea", filters={"role": "user"})


async def test_adapter_reports_indexing_failures() -> None:
    library = FakeLibraryRetriever()
    library.error = RuntimeError("embedding server is down")
    adapter = RagRetriever(load_settings(), retriever=library)

    with pytest.raises(MemoryIndexError, match="embedding server is down"):
        await adapter.index_text("fact-1", "likes tea")


async def test_adapter_does_not_close_an_injected_library() -> None:
    library = FakeLibraryRetriever()
    adapter = RagRetriever(load_settings(), retriever=library)

    await adapter.aclose()

    assert library.closed is False


async def test_adapter_reports_an_unusable_library_as_a_config_error() -> None:
    # No injection: with the library absent the import fails, with the library
    # present the empty provider_config fails. Both are configuration errors.
    settings = load_settings(rag={"top_k": 5, "provider_config": {}})
    adapter = RagRetriever(settings)

    with pytest.raises(ConfigError):
        await adapter.retrieve("tea")


async def test_adapter_explains_an_installed_but_too_old_library(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The dependency pin can move ahead of the installed wheel: the package
    # imports, but the retrieval API it needs is missing.
    def missing_module(name: str) -> Any:
        raise ImportError(f"No module named {name!r}", name=name)

    monkeypatch.setattr(
        "assistant.memory.rag_adapter.importlib",
        SimpleNamespace(import_module=missing_module),
    )
    monkeypatch.setattr(
        "assistant.memory.rag_adapter.metadata",
        SimpleNamespace(
            version=lambda _name: "0.1.0",
            PackageNotFoundError=metadata.PackageNotFoundError,
        ),
    )

    with pytest.raises(ConfigError, match=r"0\.1\.0 is installed"):
        await RagRetriever(load_settings()).retrieve("tea")


def test_backend_settings_require_an_embedding_model() -> None:
    with pytest.raises(ValueError):
        RagBackendSettings.model_validate({})

    config = RagBackendSettings.model_validate({"embedding_model": "bge-m3"})
    assert config.db_path == "data/rag_store.db"
    assert config.embedding_provider == "ollama"
    assert config.embedding_dim == 1024


# =========================================================================
# Real library (skipped when `documentation-helper` is not installed)
# =========================================================================


class _DeterministicEmbeddings:
    """Maps tea-related text to the query vector and everything else away."""

    async def post_embedding(self, text: str) -> list[float]:
        return self._vector(text)

    async def post_embeddings(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    @staticmethod
    def _vector(text: str) -> list[float]:
        return [1.0, 0.0, 0.0, 0.0] if "tea" in text else [0.0, 1.0, 0.0, 0.0]


async def test_memory_round_trip_against_the_real_library(tmp_path: Path) -> None:
    # Skip when the package is absent *or* too old (no retrieval API yet).
    pytest.importorskip("documentation_helper.retrieval")

    from documentation_helper.embedding_provider import LocalEmbeddingProvider
    from documentation_helper.retrieval import RagRetriever as LibraryRetriever
    from documentation_helper.storage.storage_manager import StorageManager

    storage = StorageManager(
        db_provider="sqlite",
        db_path=str(tmp_path / "rag_store.db"),
        uploads_dir=str(tmp_path / "uploads"),
        embedding_dim=4,
    )
    library = LibraryRetriever(
        embedding_provider=LocalEmbeddingProvider(
            model_name="fake-embedding-model",
            backend=_DeterministicEmbeddings(),
        ),
        vector_store=storage,
    )
    service = _memory(RagRetriever(load_settings(), retriever=library))

    try:
        fact = await service.remember_fact("I like green tea", "p1")
        await service.remember_fact("I like coffee", "p2")
        user = _message("m1", "c1", Role.user, "I like green tea")
        answer = _message("m2", "c1", Role.assistant, "Noted")
        await service.index_turn("c1", "p1", user, answer)

        facts = await service.recall_facts("tea", "p1")
        assert [chunk.id for chunk in facts] == [fact.id]
        assert facts[0].metadata["doc_id"] == fact.id
        assert facts[0].metadata["kind"] == "fact"

        dialogue = await service.recall_dialogue("tea", "p1")
        assert [chunk.id for chunk in dialogue] == ["turn:m1:m2"]
        assert await service.recall_dialogue("tea", "p2") == []

        await service.purge_chat("c1")
        assert await service.recall_dialogue("tea", "p1") == []
        remaining = await service.recall_facts("tea", "p1")
        assert [chunk.id for chunk in remaining] == [fact.id]

        await service.delete_memory(fact.id)
        assert await service.recall_facts("tea", "p1") == []
    finally:
        library.close()
