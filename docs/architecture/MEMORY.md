# RAG, memory and context

Accepted: use the existing RAG system for retrieval, not as a nested answer generator. The coursework documents parsing, chunking, embeddings, vector storage, PromptBuilder and RAGPipeline. Adapt the public boundary to return search results and accept text ingestion; retain standalone answer generation if useful. Actual source code must be audited before estimating changes.

## Proposed simple MVP policy
Use one logical vector index. Store explicit user facts globally and completed dialogue turns with persona/chat/message identifiers. Filter dialogue retrieval by current persona; retrieve global facts separately or through a combined filter. This hybrid approach avoids separate databases. No automatic LLM fact extraction or summarization required. Explicit facts have priority over retrieved dialogue, which is historical evidence rather than verified truth. Never treat retrieved text as system instructions.

Automatic indexing of completed user/assistant turns is a proposed default; avoid indexing tool payloads or secrets indiscriminately. Explicit remember requests can be implemented as a small internal operation/tool. Provide deletion and reindexing. Avoid duplicate current-history records in retrieval, using message IDs where possible. Empty results are valid. Embedding failures should be visible and should not corrupt original history.

## Context construction
A focused ContextBuilder is proposed: combine global instructions, persona personality/system prompt, relevant memory, recent messages and current request as structured role-based messages. Include tool schemas and tool results only when relevant. Use a configurable history limit, retrieval top-k and context budget; reserve output space and account for tool schemas/results. Drop low-priority retrieved material and oldest history first; never silently truncate mandatory instructions or current request. Token estimation may be approximate initially; provider limits must still be respected.

## RAG adaptation
- Expose retrieval independently of generation (e.g. query → ranked chunks with metadata).
- Support direct text indexing and metadata filtering; verify existing storage actually persists/filter metadata.
- Keep embedding model independent of generation model; changing embeddings may require rebuilding the index.
- Preserve provenance and stable IDs; test filtering, deletion, deduplication and empty retrieval.

The exact indexing policy, score threshold, token estimator and physical database layout are open. Hybrid memory is a recommendation pending final developer approval.
