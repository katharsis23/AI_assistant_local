# RAG, memory and context

Accepted: use the existing RAG system for retrieval, not as a nested answer generator. The library keeps parsing, chunking, embeddings, vector storage, PromptBuilder and RAGPipeline for standalone use, while its public boundary was reduced to a retrieval-only API (below). The audit, edit list and verification live in the [RAG edit plan](RAG_EDIT_PLAN.md).

## Memory policy (implemented)

One logical vector index holds two kinds of record. Explicit user facts are stored globally unless a persona is given; completed dialogue turns carry `persona_id`, `chat_id` and `message_id`. Dialogue is filtered by the active persona and global facts are read through a separate query, so the hybrid needs no second database. Explicit facts outrank retrieved dialogue, which is historical evidence rather than verified truth, and retrieved text is never treated as instructions (EC-13). No automatic LLM fact extraction or summarization is required.

**Two scopes, two filters.** A persona's own facts and dialogue are queried with `persona_id=<id>`. Shared facts are indexed under the `__global__` sentinel scope (`GLOBAL_PERSONA_SCOPE`) because the backend drops `None` tags; `MemoryService.recall_facts` runs a scoped and a global query and merges them scoped-first, de-duplicated by id. A persona therefore never receives another persona's facts (EC-14) while global facts reach every persona (EC-16).

**Indexing policy.** Finished user/assistant turn pairs are indexed automatically; only those two messages are embedded, so tool payloads and secrets never enter the index. Explicit remember requests reach the same operation through two entry points: `Assistant.remember` and the `remember_fact` tool (`tools/remember.py`). Deletion and chat purge exist (see *RAG adaptation*), and re-indexing the same `doc_id` replaces its document. Empty results are valid, and embedding failures are visible without touching stored history.

## Context construction (implemented)

`ContextBuilder` combines persona instructions, recalled memory, recent history and the current request into role-based messages. Sources are async and ordered by priority, highest first: `PersonaSource` (100, non-droppable together with the current request), `FactsSource` (80), `HistorySource` (50), `DialogueMemorySource` (40). Recalled facts and turns are wrapped as delimited **background data** system messages, never instructions (EC-13), and a dialogue hit whose `message_id` already appears in recent history is skipped so the model never sees the same turn twice.

**Budget.** `TokenEstimator` is `ceil(chars / 4)` over whitespace-normalised text; `context_budget` minus `reserved_output_tokens` is the room for context. Items are added in priority order and a droppable item that would overflow is skipped, so recalled material and old history go before any mandatory item; persona instructions and the current request are never dropped. Tool schemas are advertised only when the provider reports tool calling and are passed through untouched — they are not yet counted against the budget. Tool results appear only inside the bounded tool loop. The per-turn `set_expression` tool (`tools/expression.py`, ADR-016) is appended to the advertised specs the same way when the persona declares expressions.

## RAG adaptation

Implemented as a retrieval-only library (`documentation_helper`), consumed by `memory/rag_adapter.py`; the answer pipeline is never imported (ADR-018, ADR-025). Details and measurements: [RAG edit plan](RAG_EDIT_PLAN.md).

- **Retrieval without generation.** `documentation_helper.retrieval.RagRetriever` (contract `IRetriever` in `protocols/retrieval.py`) exposes `retrieve(query, top_k, filters)`, `index_text(doc_id, text, metadata)`, `delete(doc_ids)` and `delete_where(filters)`; it never builds a prompt or calls an LLM.
- **Metadata is persisted and filtered.** Metadata lives in the chunk's stored tags and is queried with SQLite JSON functions. `ChunkMetadata`/`RetrievalFilter` are closed models (`extra="forbid"`) accepting `kind` (`fact`/`turn`), `persona_id`, `chat_id`, `message_id` and, on the filter, `doc_id`, so a typo fails loudly instead of quietly matching nothing. A global fact carries the `__global__` sentinel as its `persona_id` tag because the store drops `None` values. Filtering runs **after** the vector scan: the store cannot push predicates into the KNN query, so a very selective filter still pays a full scan (20k chunks × 1024 dims, `top_k=5`: ~32 ms unfiltered, 175–210 ms for a 1–2 % filter, ~430 ms for ≤4 matches).
- **No silent truncation when filtering.** sqlite-vec rejects `k > 4096`; the library caps its over-fetch at `MAX_KNN_K = 4096` and falls back to exact filtered ranking (`search_filtered`, same L2 metric) when the capped window cannot cover the filter, and rejects an oversized `k` with `ValueError`.
- **Embedding model is independent of the generation model.** `rag.provider_config.embedding_model` (e.g. `bge-m3`, 1024 dims) is required; changing it rebuilds the index because old vectors are incomparable.
- **Provenance and stable IDs.** `doc_id` is `turn:<user_message_id>:<assistant_message_id>` for an indexed turn and `fact-<hex>` for an explicit fact; re-indexing the same `doc_id` replaces its document, and `Assistant.delete_memory` removes the fact from the database and then from the index (EC-11). `Assistant.delete_chat` deletes the history first and then calls `MemoryService.purge_chat` (`delete_where({"chat_id": ...})`), so a deleted chat's turn embeddings leave the index too; recall stays persona-filtered either way (EC-14).
- **Distribution.** The library lives in its own repository and is installed from a pinned git reference, not vendored or copied; see [Distribution](RAG_EDIT_PLAN.md#distribution).

## Known gaps

- **Persona deletion leaves embeddings behind.** `Assistant.delete_persona` cascades in the database but that persona's turn and fact documents stay in the index, so a recreated persona id could resurface stale text; a per-persona `delete_where({"persona_id": ...})` is a follow-up, and the `__global__` facts must be kept (persona filtering still prevents cross-persona leakage, EC-14).
- **Context budget is still heuristic.** Token counting is `ceil(chars / 4)` and tool schemas are not yet counted in the budget (TODO §12 step 3).
- **A failed turn index is not retried.** The answer and history are persisted and the turn succeeds with a warning, but that turn is never embedded, so it stays absent from dialogue recall until something re-indexes it; a pending marker plus a background retry is a follow-up.

The score threshold, calibrated tokenizer, physical database layout and a richer expression schema remain open. Known library limits (no score threshold, no hybrid/BM25 search, no multi-vector reranking, single-writer SQLite) are listed in [Known limitations](RAG_EDIT_PLAN.md#known-limitations).
