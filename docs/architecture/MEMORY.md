# RAG, memory and context

Accepted: use the existing RAG system for retrieval, not as a nested answer generator. The library keeps parsing, chunking, embeddings, vector storage, PromptBuilder and RAGPipeline for standalone use, while its public boundary was reduced to a retrieval-only API (below). The audit, edit list and verification live in the [RAG edit plan](RAG_EDIT_PLAN.md).

## Proposed simple MVP policy
Use one logical vector index. Store explicit user facts globally and completed dialogue turns with persona/chat/message identifiers. Filter dialogue retrieval by current persona; retrieve global facts separately or through a combined filter. This hybrid approach avoids separate databases. No automatic LLM fact extraction or summarization required. Explicit facts have priority over retrieved dialogue, which is historical evidence rather than verified truth. Never treat retrieved text as system instructions.

Automatic indexing of completed user/assistant turns is the implemented default; tool payloads and secrets are never indexed because only the user and assistant messages of a finished turn are embedded. Explicit remember requests are implemented twice over one operation — the `remember` facade method and the `remember_fact` tool. Deletion and re-indexing exist (below). Empty results are valid. Embedding failures are visible and do not corrupt original history.

## Context construction
A focused ContextBuilder is proposed: combine global instructions, persona personality/system prompt, relevant memory, recent messages and current request as structured role-based messages. Include tool schemas and tool results only when relevant. Use a configurable history limit, retrieval top-k and context budget; reserve output space and account for tool schemas/results. Drop low-priority retrieved material and oldest history first; never silently truncate mandatory instructions or current request. Token estimation may be approximate initially; provider limits must still be respected.

## RAG adaptation

Implemented as a retrieval-only library (`documentation_helper`), consumed by `memory/rag_adapter.py`; the answer pipeline is never imported (ADR-018, ADR-025). Details and measurements: [RAG edit plan](RAG_EDIT_PLAN.md).

- **Retrieval without generation.** `documentation_helper.retrieval.RagRetriever` (contract `IRetriever` in `protocols/retrieval.py`) exposes `retrieve(query, top_k, filters)`, `index_text(doc_id, text, metadata)`, `delete(doc_ids)` and `delete_where(filters)`; it never builds a prompt or calls an LLM.
- **Metadata is persisted and filtered.** Metadata lives in the chunk's stored tags and is queried with SQLite JSON functions. `ChunkMetadata`/`RetrievalFilter` are closed models (`extra="forbid"`) accepting `kind` (`fact`/`turn`), `persona_id`, `chat_id`, `message_id` and, on the filter, `doc_id`, so a typo fails loudly instead of quietly matching nothing. Filtering runs **after** the vector scan: the store cannot push predicates into the KNN query, so a very selective filter still pays a full scan (20k chunks × 1024 dims, `top_k=5`: ~32 ms unfiltered, 175–210 ms for a 1–2 % filter, ~430 ms for ≤4 matches).
- **No silent truncation when filtering.** sqlite-vec rejects `k > 4096`; the library caps its over-fetch at `MAX_KNN_K = 4096` and falls back to exact filtered ranking (`search_filtered`, same L2 metric) when the capped window cannot cover the filter, and rejects an oversized `k` with `ValueError`.
- **Embedding model is independent of the generation model.** `rag.provider_config.embedding_model` (e.g. `bge-m3`, 1024 dims) is required; changing it rebuilds the index because old vectors are incomparable.
- **Provenance and stable IDs.** `doc_id` is `turn:<user_message_id>:<assistant_message_id>` for an indexed turn and `fact-<hex>` for an explicit fact; re-indexing the same `doc_id` replaces its document, and `Assistant.delete_memory` removes the fact from the database and then from the index (EC-11). `purge_chat()` (`delete_where({"chat_id": ...})`) is implemented and tested but not yet called from `Assistant.delete_chat`, so a deleted chat's turn embeddings remain in the index until that wiring is added; recall stays persona-filtered either way (EC-14).
- **Distribution.** The library lives in its own repository and is installed from a pinned git reference, not vendored or copied; see [Distribution](RAG_EDIT_PLAN.md#distribution).

## Known gaps

- **Recall is not injected into a chat turn yet.** `FactsSource` and `DialogueMemorySource` in `core/context.py` return `[]`, so a turn is indexed but never reads memory back; wiring them (and excluding turns already present in history by `message_id`) belongs to the remainder of §12 step 3 with the context budget.
- **Global facts are not recalled.** `MemoryService.recall_facts` filters on `kind=fact` **and** `persona_id`, while a fact stored with `persona_id=None` has no `persona_id` tag, so shared facts are written but never returned; a persona-independent recall path is needed before the "global fact" wording is accurate.
- **Chat deletion leaves embeddings behind.** `Assistant.delete_chat` does not call `MemoryService.purge_chat`, so a deleted chat's turns remain in the index (persona filtering still prevents cross-persona leakage, EC-14).

The exact indexing policy, score threshold, token estimator and physical database layout are open. Hybrid memory is a recommendation pending final developer approval. Known library limits (no score threshold, no hybrid/BM25 search, no multi-vector reranking, single-writer SQLite) are listed in [Known limitations](RAG_EDIT_PLAN.md#known-limitations).
