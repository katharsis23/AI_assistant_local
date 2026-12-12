# Open architecture questions

These are implementation decisions, not blockers to the agreed architecture. Do not silently turn recommendations into accepted decisions.

## Q/A:
1. Confirm hybrid memory: automatic turn indexing and explicit fact storage are implemented, but ADR-014 is still **Proposed**. An explicit "disable RAG" mode is open — `RetrieverName` has a single member, and a failing retriever degrades a turn to a warning instead of turning memory off (ADR-025).
2. Answered for the RAG library: it was audited and reduced to a retrieval-only API with persisted metadata filtering and a working distribution (ADR-025, [RAG edit plan](RAG_EDIT_PLAN.md)). The notes audit and the QML client remain open under Q7.
3. Choose image storage strategy (schema and migration strategy are decided: ADR-021).
4. Choose expression trigger encoding and fallback semantics.
5. Choose the configuration file location (`$XDG_CONFIG_HOME`) and precedence details; the remote LLM adapter (DeepSeek) and capability declaration are decided (ADR-022).
6. Specify contracts, tool loop limits, context budgeting, transaction and cancellation behavior.
7. Specify endpoint DTOs and UI details. IPC is decided: uvicorn on a Unix domain socket by default with the Qt bridge sharing the validated DTOs (ADR-023).

Answered: the license is MIT (ADR-005); third-party dependency licenses still need verification.

Resolve each question when its vertical slice is implemented. Record significant decisions in the decision log.
