# Open architecture questions

These are implementation decisions, not blockers to the agreed architecture. Do not silently turn recommendations into accepted decisions.

- Confirm hybrid memory, automatic indexing and explicit fact storage; decide RAG disable/failure policy.
- Inspect actual RAG/notes/QML code; determine reuse, library API and metadata support.
- Choose physical DB layout, image storage, schema and migration strategy.
- Choose expression trigger encoding and fallback semantics.
- Choose configuration file format, precedence, remote LLM adapter and capability detection.
- Specify contracts, tool loop limits, context budgeting, transaction and cancellation behavior.
- Choose IPC, endpoint DTOs and UI details.
- Select MIT or GPL and verify dependency licenses.

Resolve each question when its vertical slice is implemented. Record significant decisions in the decision log.
