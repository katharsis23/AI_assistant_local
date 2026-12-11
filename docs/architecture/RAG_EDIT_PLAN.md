# RAG library edit plan

**Purpose:** exact changes required in the RAG system project
(`/home/daniel/Projects/AI_documentation_helper`, Python package
`documentation_helper`) so this assistant can consume it as a **retrieval-only
library**.

Status: plan only. This document records what must change in the RAG repository;
it does not claim that any of those edits have been made. This repository keeps
FastAPI as its transport (ADR-018); the RAG library is imported in-process, never
called over HTTP.

## Target boundary (what the assistant needs)

The assistant's `memory/rag_adapter.py` will depend on exactly these operations:

```python
retrieve(query: str, top_k: int = 5, filters: Mapping[str, Any] | None = None) -> list[SearchResult]
index_text(doc_id: str, text: str, metadata: Mapping[str, Any] | None = None) -> None
delete(doc_ids: Sequence[str]) -> None
delete_where(filters: Mapping[str, Any]) -> None
```

No generation happens in this path. `RAGPipeline.answer_query()` may stay for the
library's own standalone use, but it must be rebuilt on top of `retrieve()` so
there is a single retrieval code path.

## Current state (verified in source)

| File | What exists today | Gap |
|---|---|---|
| `src/documentation_helper/rag_pipeline.py` | `RAGPipeline.ingest_document()`, `answer_query()` | retrieval is buried inside `answer_query()`; no generation-free entry point |
| `src/documentation_helper/protocols/storage.py` | `IVectorStorage.add / search / delete_by_document / list_documents` | no `index_text`, no delete-by-ids, no delete-by-filter |
| `src/documentation_helper/storage/storage_manager.py` | `search()` reads only `filters["doc_id"]`; stores `tags` as JSON | metadata (`persona_id`, `chat_id`, `message_id`, `kind`) is stored but not filterable |
| `src/documentation_helper/storage/sqlite_provider.py` | `vec0` `chunk_vectors`, `documents`, `chunks`; `search_document(doc_id)` | KNN filter supports only `doc_id` |
| `src/documentation_helper/protocols/chunker.py` | `Chunk` (with `tags: dict`), `SearchResult(chunk, score)` | usable as the raw domain model |
| all modules | imports use `src.documentation_helper.*`; no `src/__init__.py` | breaks when the package is installed as a library |

## Required edits

1. **Normalize imports (prerequisite).**
   Replace `from src.documentation_helper...` with `from documentation_helper...`
   across `src/documentation_helper/**`, and update the run command
   (`uvicorn documentation_helper.main:app`) and `[tool.poetry].packages`
   (`packages = [{include = "documentation_helper", from = "src"}]`) so the
   package installs and imports as `documentation_helper`. Remove the reliance on
   the implicit `src` namespace package.

2. **Add a generation-free retrieval entry point.**
   Add `retrieve(query, top_k=5, filters=None) -> list[SearchResult]`, implemented
   as `embed_query(query)` then `vector_store.search(...)`. Put it on a public
   facade (for example a new `RagRetriever` in
   `src/documentation_helper/retrieval.py`, or a method on `RAGPipeline`). It makes
   no LLM call, and an empty result is valid (`[]`, EC-03).

3. **Rewrite `RAGPipeline.answer_query()` on top of `retrieve()`.**
   `answer_query()` becomes `retrieve()` → `PromptBuilder(...).build()` →
   `llm.query()`, so there is one retrieval code path.

4. **Metadata persistence + filtering (biggest unknown).**
   Extend `search()` / `SQLiteProvider.search_document()` so `filters` can match
   the metadata the assistant relies on: `kind` (`fact` | `turn`), `persona_id`,
   `chat_id`, `message_id`. Two options:
   - **JSON1 (least schema churn):** keep `chunks.tags` JSON and filter with
     `json_extract(tags, '$.kind') = ?` etc.; add indexes for the hot fields.
   - **Dedicated columns (simpler/faster SQL):** add `kind`, `persona_id`,
     `chat_id`, `message_id` columns to `chunks` (or a small metadata table) plus
     indexes.
   Metadata must round-trip: extend `StorageManager._chunk_to_row` /
   `_row_to_search_result`, and build parameterized `WHERE` clauses safely.

5. **Deletion (EC-11).**
   Add `delete(doc_ids: Sequence[str])` — delete chunks, vectors and document rows
   by id (generalize the existing `delete_by_document`). Add `delete_where(filters)`
   to delete by metadata filter, so deleted chats/memories cannot reappear in
   retrieval.

6. **Direct text indexing.**
   Add `index_text(doc_id, text, metadata)` that embeds a single text and stores
   one chunk+vector with the given metadata, without file parsing. Used to index a
   finished dialogue turn or an explicit fact. Keep `ingest_document()` for files.

7. **Decoupling contract.**
   The library defines its own `Chunk` / `SearchResult` and imports **nothing**
   from `assistant`. The assistant's `memory/rag_adapter.py` maps the library
   `SearchResult` → `RetrievedChunk(id, text, score, metadata)`. If the library
   stays synchronous, the adapter wraps calls in `asyncio.to_thread`.

8. **Embedding independence (already true — keep).**
   Generation and embedding models are independent; changing the embedding model
   requires a full reindex (record the model in settings as a RAG setting).

## Tests to add in the RAG project

- filter by `kind` / `persona_id` / `chat_id` / `message_id`
- delete by id list and by metadata filter
- empty index returns `[]`
- duplicate `doc_id` handling
- persistence across restart

## Out of scope

- The library's own FastAPI app, `PromptBuilder` and LLM providers stay for
  standalone use; the assistant does not call them over HTTP.
- No reranking, caching or generation changes are required for this integration.

## Acceptance criteria

- The assistant can `retrieve()`, `index_text()`, `delete()` and `delete_where()`
  with no generation in the retrieval path.
- Retrieval returns metadata and honors the filters above.
- Deleted records never reappear (EC-11).
- The library installs and imports as `documentation_helper` with no `assistant`
  imports.

## References

- [CLASS_DIAGRAM.md §8](CLASS_DIAGRAM.md) — "Changes needed in the RAG library".
- [MEMORY.md](MEMORY.md) — retrieval-only boundary and memory policy.
- [EDGE_CASES.md](../EDGE_CASES.md) — EC-03, EC-11, EC-13.
