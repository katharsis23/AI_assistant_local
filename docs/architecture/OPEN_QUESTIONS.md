# Open architecture questions

These are implementation decisions, not blockers to the agreed architecture. Do not silently turn recommendations into accepted decisions.

## Q/A:
1. Confirm hybrid memory, automatic indexing and explicit fact storage; decide RAG disable/failure policy.
2. Inspect actual RAG/notes/QML code; determine reuse, library API and metadata support.
3. Choose image storage strategy (schema and migration strategy are decided: ADR-021).
4. Choose expression trigger encoding and fallback semantics.
5. Choose the configuration file location (`$XDG_CONFIG_HOME`) and precedence details; the remote LLM adapter (DeepSeek) and capability declaration are decided (ADR-022).
6. Specify contracts, tool loop limits, context budgeting, transaction and cancellation behavior.
7. Specify endpoint DTOs and UI details. IPC is decided: uvicorn on a Unix domain socket by default with the Qt bridge sharing the validated DTOs (ADR-023).

Answered: the license is MIT (ADR-005); third-party dependency licenses still need verification.

Resolve each question when its vertical slice is implemented. Record significant decisions in the decision log.
