# Edge cases

Global cases to consider when relevant. This is a planning checklist, not a claim that all cases are implemented.

| ID | Area | Expected behavior / consideration |
|---|---|---|
| EC-01 | Configuration | Missing, malformed or unsupported configuration produces a clear error; no silent provider substitution. |
| EC-02 | Providers | Unavailable endpoint, timeout, invalid response or unsupported capability is reported clearly. |
| EC-03 | Context | Empty history or no relevant retrieval results must not crash the application. Context limits are respected: history is injected as the newest **completed** turns that fit, whole turns only (a tool call and its result never split, no orphan tool messages), restored to chronological order; the current query is mandatory and an oversized required context (core rules + persona + query over budget) is a typed `context_budget_exceeded` error, never a silent overflow (A3). |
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
| EC-17 | Memory | Contradicted memories: recall must surface provenance and dates so the model can show both versions and ask the user; write-time contradiction detection is deferred; A/B dual answers are rejected (not scalable). Level 1 (MVP): index each fact/turn with an ISO 8601 `created_at`, render date and source in the facts/dialogue background item, and instruct the model that memories may conflict — present both and ask. Level 2 (deferred): detect likely conflicts on write (embedding proximity + negation) and supersede/flag the older record. Level 3 (rejected): generate two candidate answers for the user to choose. |
| EC-18 | Memory | Reserved persona ids: `__global__` is the internal scope for global facts, never a persona. Every persona and memory create/update path rejects it (`DatabaseController.save_persona`/`ensure_persona`/`save_memory_entry`, `MemoryService.remember_fact`, hence `PUT /personas/{id}` and `POST /memories`) with a typed `invalid_request`; records written before the rule are reported at startup (one `WARNING` per record) and left in place — never deleted silently (A5). |
| EC-19 | Streaming | Streamed turns (`POST /chat/stream`, `chat_stream`) are additive; `POST /chat` stays the default. A provider whose declared `streaming` capability is false (or a provider that cannot report capabilities) refuses a streamed turn with a typed `unsupported_capability` (`501`) *before* the user turn is stored, and the client keeps working through `chat()`; an invalid request keeps `400`. A failure after the first frame cannot change the status, so it arrives as an `error` event with the shared `{code, message}` envelope and the typed code survives end to end (never a broken connection or a raw traceback). Chunks that are not JSON, have the wrong shape or carry malformed tool arguments are `invalid_provider_response`; timeouts and refused connections map to `provider_timeout`/`provider_unavailable` like the non-streaming path. The bounded tool loop still bounds a streamed turn, and the final answer is persisted and indexed once, exactly like `chat()`. A client that disconnects mid-stream leaves the persisted user turn (and any tool messages already produced) in history; cancellation semantics stay C4. The request log line is written at headers time, so its duration is time-to-first-frame, not the whole stream. |

### EC-17 note

Policy for contradicted memories (recorded, not implemented; an orchestration-layer concern per ADR-028, not a storage concern): **provenance first** — a recalled chunk must be self-describing; **dates** come from an ISO 8601 `created_at` value added to `ChunkMetadata` (needs the library schema/version guard, see the [RAG edit plan](architecture/RAG_EDIT_PLAN.md#follow-up-backlog-recorded-not-implemented)); **conflict handling is a prompt-level instruction** at Level 1 (surface both versions and ask the user) rather than silent last-write-wins, because silent overwriting is the failure EC-11 already forbids in the opposite direction. Level 2 (write-time superseding) and Level 3 (A/B answers) stay deferred/rejected as stated in the row.

Third-party tools are trusted code; input validation is not a sandbox. Add regression tests for confirmed bugs and update this index only for cross-cutting cases.


