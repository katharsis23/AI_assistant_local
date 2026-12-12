# Open architecture questions

These are implementation decisions, not blockers to the agreed architecture. Do not silently turn recommendations into accepted decisions.

## Q/A:
1. Confirm hybrid memory and accept or revise ADR-014: automatic turn indexing and explicit fact storage are implemented (MEMORY.md), but ADR-014 is still **Proposed**. An explicit "disable RAG" mode is open — `RetrieverName` has a single member. A broken retriever now fails recall with a typed error, while an indexing failure degrades to a warning (ADR-025).
2. Answered for the RAG library: it was audited and reduced to a retrieval-only API with persisted metadata filtering and a working distribution (ADR-025, [RAG edit plan](RAG_EDIT_PLAN.md)). The notes audit and the QML client remain open under Q7.
3. Choose image storage strategy (schema and migration strategy are decided: ADR-021).
4. Answered: expression trigger encoding and fallback semantics are decided and implemented (ADR-016): `set_expression(expression_id)`, validated by `ExpressionResolver`, with a `default_expression` fallback. Image storage stays under Q3.
5. Choose the configuration file location (`$XDG_CONFIG_HOME`) and precedence details; the remote LLM adapter (DeepSeek) and capability declaration are decided (ADR-022).
6. Specify remaining contracts, transaction and cancellation behavior. Tool loop limits are implemented (`tools.max_iterations`); context budgeting is heuristic (`ceil(chars / 4)`, tool schemas not counted) and still open.
7. Specify endpoint DTOs and UI details. IPC is decided: uvicorn on a Unix domain socket by default with the Qt bridge sharing the validated DTOs (ADR-023).

Answered: the license is MIT (ADR-005); third-party dependency licenses still need verification.

Resolve each question when its vertical slice is implemented. Record significant decisions in the decision log.
