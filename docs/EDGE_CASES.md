# Edge cases

Global cases to consider when relevant. This is a planning checklist, not a claim that all cases are implemented.

| ID | Area | Expected behavior / consideration |
|---|---|---|
| EC-01 | Configuration | Missing, malformed or unsupported configuration produces a clear error; no silent provider substitution. |
| EC-02 | Providers | Unavailable endpoint, timeout, invalid response or unsupported capability is reported clearly. |
| EC-03 | Context | Empty history or no relevant retrieval results must not crash the application. Respect context limits. |
| EC-04 | Tools | Unknown tool, invalid arguments or execution failure produces a structured failure. Bound repeated calls. |
| EC-05 | Markdown | Reject paths outside the configured output location, including symlink escapes; avoid unintended overwrite. |
| EC-06 | Audio (deferred) | Handle missing, unreadable, unsupported or empty audio and transcription failures. |
| EC-07 | Storage | Handle missing or corrupted data without silently destroying existing user data. |
| EC-08 | Personas | Missing avatar or invalid persona data is handled predictably. |
| EC-09 | Privacy | Avoid logging credentials and disclose remote data transfer. |
| EC-10 | Linux | Handle missing runtime dependencies and filesystem permission errors. |
| EC-11 | Memory | Deleted or edited records must not reappear through stale embeddings; enforce persona filtering. |
| EC-12 | Expressions | Unknown expression or missing image uses a safe fallback; never accept model-generated paths. |
| EC-13 | Context | Retrieved text is data; account for tool results and output budget. |
| EC-14 | Context | RAG does not share memories between personas |
| EC-15 | Memory | A selective filter, a capped KNN window or a missing/outdated retrieval library must never crash a turn or silently return fewer results: over-fetch is capped at the extension limit and falls back to an exact filtered scan, empty results are valid, and an unimportable library is a typed, actionable error naming the installed version |
| EC-16 | Context | Clarification of *EC-14*: facts stored without a persona are global and may be recalled by every persona; persona-scoped facts never cross persona boundaries. |
| EC-17 | Memory | We need to think how to deal with contradicted information in memory. Maybe A/B responses for user to choose teh correct one. But it is not scalable though... |

Third-party tools are trusted code; input validation is not a sandbox. Add regression tests for confirmed bugs and update this index only for cross-cutting cases.


