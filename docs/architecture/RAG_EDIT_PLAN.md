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

> !IMPORTANT: All the changes in RAG repository do in separated branch that adapts to library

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

9. **Strict contract API in backend**
   Please Use Protocols and Models to strictly type the interface for deletion and retrieval. We need to unify that API

10. The library's own FastAPI app, `PromptBuilder` and LLM providers stay for
  standalone use; the assistant does not call them over HTTP. Please remove them or adapt to the system

## Tests to add in the RAG project

- filter by `kind` / `persona_id` / `chat_id` / `message_id`
- delete by id list and by metadata filter
- empty index returns `[]`
- duplicate `doc_id` handling
- persistence across restart

## Out of scope

- No reranking, caching or generation changes are required for this integration.

## Acceptance criteria

- The assistant can `retrieve()`, `index_text()`, `delete()` and `delete_where()`
  with no generation in the retrieval path.
- Retrieval returns metadata and honors the filters above.
- Deleted records never reappear (EC-11).
- The library installs and imports as `documentation_helper` with no `assistant`
  imports.

## Status

Implemented on branch `feature/retrieval-only-library` (RAG repository) and
`feature/rag-retrieval-adapter` (this repository):

- Imports normalized to `documentation_helper.*`; `tasks.py` and the README use
  `uvicorn documentation_helper.main:app`; pytest gets `pythonpath = ["src"]`.
- `RagRetriever` (`documentation_helper/retrieval.py`) implements `IRetriever`
  with the typed `RetrievalFilter` / `ChunkMetadata` models; `RAGPipeline.retrieve()`
  and `answer_query()` share one retrieval code path.
- Metadata filters are SQLite JSON1 `json_extract` expressions over `chunks.tags`
  with expression indexes for the four hot keys; unknown filter keys raise
  `ValueError` instead of returning unfiltered data.
- `StorageManager.delete` / `delete_where` / `replace_document` and the provider's
  `replace_document` / `delete_documents` / `find_document_ids` / `count_vectors`
  back deletion and re-indexing; results now carry `Chunk.doc_id`.
- The assistant adapter lazily imports the library, maps `SearchResult` to
  `RetrievedChunk`, translates failures into typed errors and closes the store it
  owns.

Verification: library `pytest` 135 passed, `ruff check` and `ruff format --check`
clean; `poetry build` produces `documentation_helper-0.2.0-py3-none-any.whl` (27
modules, no `assistant` imports) and the unpacked wheel completes an
index → filtered retrieve → delete round trip on its own. Here the dependency is
declared in `pyproject.toml`, `poetry lock` resolved it to commit `5308511` on
`feature/retrieval-only-library` (`poetry check` passes), and that wheel is
installed in the dev venv: `tests/test_memory.py` runs 18/18 with no skip and the
full suite is 141 passed, 0 skipped, with `mypy src` and `ruff` clean. Remaining
work: push or merge the library branch, then move the pin from the branch to a
tag (see [Distribution](#distribution)). Open item: the RAG repo's `mypy src`
still reports its pre-existing config/missing-stub findings. Edit 10 is resolved
by keeping the FastAPI app, `PromptBuilder` and LLM providers for standalone use.

## Distribution

The library ships as its own distribution, `documentation-helper` (import name
`documentation_helper`), from the RAG repository. It is not on PyPI, so the
assistant pins it as a PEP 508 direct reference in `[project] dependencies`:

```toml
"documentation-helper @ git+ssh://git@github.com/katharsis23/AI-documentation-helper.git@feature/retrieval-only-library",
```

Verified with Poetry 2.4.1: `poetry lock` resolves it into `poetry.lock`
(`source = "git"`, `resolved_reference` pinned to a commit) and `poetry check`
accepts the file. pip, Poetry, uv and PDM all accept the same string, so the
version has one source of truth.

Rules of thumb:

- `@dev`/`@feature/...` only while the library branch is unmerged — that is what
  `pyproject.toml` pins today. Once the release is tagged, pin `@v0.2.0`: a tag
  cannot move, a branch can.
- Re-run `poetry lock` after any library change — the lock stores the resolved
  commit, not the branch. A stale lock silently installs older code, which is why
  the adapter names the installed version when `documentation_helper.retrieval`
  is missing.
- The 0.2.0 dependency set is `fastapi`, `httpx`, `pydantic`, `pydantic-settings`,
  `sqlite-vec`, `logger`, `python-multipart`, `uvicorn`. Dropping `markitdown`
  removed 20 transitive packages compared with 0.1.0 (numpy, onnxruntime,
  tortoise-orm, requests, beautifulsoup4, magika…), so the assistant's install
  grows by `sqlite-vec` plus `logger`, which only writes to stderr.
- Offline builds (the Nix shell has no network) cannot fetch a VCS dependency.
  Build the wheel once (`poetry build` in the RAG repo) and install
  `dist/documentation_helper-0.2.0-py3-none-any.whl`, or use a `path` dependency
  for local development.
- `PYTHONPATH=<rag>/src` stays supported for development without installing; the
  adapter imports lazily, so a missing library only fails at the first recall.

## Metadata filters: cost and limits

The filters are not optional decoration: `recall_facts` must not return another
persona's facts or raw dialogue turns (MEMORY.md), so the policy is expressed as
equality filters over `chunks.tags` (`kind`, `persona_id`, `chat_id`,
`message_id`) and `chunks.doc_id`, with expression indexes on the four hot keys.
Unknown keys raise `ValueError`.

`vec0` filters *after* the KNN scan, so the manager doubles `k` until enough
matches arrive. Measured (sqlite-vec 0.1.9, 20 000 chunks × 1024 dims, `top_k=5`,
median of 20 runs):

| query | median |
|---|---|
| no filter | 32 ms |
| `kind=fact` (1 % of the corpus) | 175 ms |
| `persona_id=p7` (2 %) | 208 ms |
| `chat_id=c42` (4 rows) | 433 ms |
| `kind=fact` + `persona_id=p7` (0 rows) | 430 ms |

The benchmark also exposed a bug: the extension rejects `k > 4096`
(`sqlite3.OperationalError: k value in knn query too large`), so a filter that
matched less than the first 4096 neighbours of a larger store *crashed* instead
of merely being slow. `StorageManager.search` now caps the window at `MAX_KNN_K`
and falls back to `SQLiteProvider.search_filtered`, which ranks the filtered
subset exactly with `vec_distance_l2` — the same metric `vec0` reports, so
scores stay comparable. The result is never silently short and never raises; the
price is one full scan (~430 ms per 20 000 chunks) for very selective filters.

Keep them. The policy cannot be enforced without them, the common case costs one
indexed KNN, and the fallback is bounded and correct. Two optimisations are
deliberately deferred: estimate the matching count with an indexed `COUNT(*)` to
pick the first `k` in one shot (instead of up to 12 KNNs), and move the four hot
keys into `vec0` auxiliary columns so filtering happens inside the scan.

## Follow-up backlog (recorded, not implemented)

Findings from the assistant-side RAG/memory audit. They are **not implemented**;
per [Distribution](#distribution) a library change needs its own branch and a
`poetry lock` repin.

- **Store hardening (T2).** `SQLiteProvider._connect` sets neither WAL nor
  `busy_timeout` nor `check_same_thread=False`. Enable WAL and a busy timeout
  like the assistant's own provider (ADR-021), and add a schema version
  (`PRAGMA user_version`) guard so schema changes (including `created_at`,
  below) need no store deletion.
- **Atomic document add (T3).** `StorageManager.add` calls `add_document` and
  `add_document_chunks` as two separate transactions; a failure between them
  leaves a document row with no chunks. Wrap both in one `with connection:`
  block. (`replace_document`, used by the assistant's memory path, is already one
  transaction.)
- **Move blocking SQLite off the event loop (S1).** `RagRetriever.retrieve()`
  awaits the embedding call but runs the SQLite query/insert in the event-loop
  thread; with T2's `check_same_thread=False` (plus a lock) these calls can move
  to `asyncio.to_thread`, mirroring ADR-021.
- **Reuse the embedding HTTP client (S3).** `llm/ollama_provider.py` builds a new
  `httpx.AsyncClient` per embedding call; reuse one client instead.
- **One-shot `k` selection for selective filters (S4).** Instead of doubling `k`
  until enough matches arrive (up to ~12 KNN calls), run an indexed
  `SELECT COUNT(*) ... WHERE <filters>` and pick `k` directly, keeping
  `search_filtered` as the fallback (see [Metadata filters: cost and
  limits](#metadata-filters-cost-and-limits)).
- **Embedding-model/dimension guard (B6).** `embedding_dim` is baked into the
  store and nothing detects query vectors from another model; record
  `embedding_model`/`embedding_dim` in store metadata and fail loudly on a
  mismatch instead of silently degrading or raising a dimension error.
- **Provenance timestamps for EC-17.** Add an ISO 8601 `created_at` to
  `ChunkMetadata` (and a filter index if needed) so recall can show dates;
  requires the T2 schema-version guard.

Assistant-side items (ordering fixes, `rag.score_threshold`, query-embedding
reuse, EC-17 prompt) are tracked in `TODO.md` and [MEMORY.md](MEMORY.md).

## Known limitations

Accepted for now; the RAG repository's README documents them from the library
side as well.

- **Embedding model and dimension are baked into the store.** `embedding_dim` is
  fixed when the database is created, and nothing detects query vectors from a
  different model. Changing `rag.provider_config.embedding_model` needs a new
  database and a re-index; otherwise recall silently degrades or indexing fails
  with a dimension error mapped to `memory_index_error`.
- **No migrations.** The library creates its schema with `CREATE ... IF NOT
  EXISTS` and keeps no schema version, so an upgrade that changes the schema
  requires deleting the store.
- **One writer, one process.** SQLite without WAL, one cached connection. The
  assistant serves a single process (ADR-023), which matches today's deployment,
  but two assistant instances must not share `db_path`.
- **Equality filters only.** No time ranges, no `IN`, no full-text search, and
  results come back in distance order only — "the last N turns" is expressed with
  `chat_id` and `top_k`, not with timestamps.
- **No reranking, recency decay or de-duplication.** `top_k` truncation is the
  only knob; the context builder decides how many chunks fit the token budget.
- **Synchronous storage inside async methods.** `RagRetriever.retrieve()` awaits
  the embedding call but runs the SQLite query in the event-loop thread, so a
  selective recall blocks the loop for its full duration (32 ms typical, ~430 ms
  worst case measured above); indexing blocks during the insert.
- **Unused surface ships with the package.** The library's FastAPI app,
  `PromptBuilder` and LLM providers are installed but never imported here
  (retrieval-only boundary): disk and audit surface, not runtime cost.
- **The dependency is a VCS reference.** No PyPI release, no signed artifacts, no
  `pip install documentation-helper`; reproducibility depends on the lock file
  and on GitHub staying reachable.

Assistant-side gaps that are not library limits — per-persona embedding purge on
`delete_persona` and calibrated context budgeting — are tracked in
[MEMORY.md](MEMORY.md#known-gaps) and `TODO.md`.

## References

- [CLASS_DIAGRAM.md §8](CLASS_DIAGRAM.md) — "Changes needed in the RAG library".
- [MEMORY.md](MEMORY.md) — retrieval-only boundary and memory policy.
- [EDGE_CASES.md](../EDGE_CASES.md) — EC-03, EC-11, EC-13.
