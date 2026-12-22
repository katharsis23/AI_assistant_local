# TODO

Unchecked items are planned, not implementation claims.

## Foundation
- [ ] **Persona welcome message (proposed, out of the current MVP scope):** store an optional opening message on the persona and show it by the clients when a chat is created or first opened, before the first user turn.
- [ ] Review architecture decisions and confirm proposed memory/tool policies.
- [x] Audit reusable RAG, notes, FastAPI and QML code and licenses.
- [x] Initialize Poetry, verify the Nix shell and test tooling (pytest/ruff/mypy).
- [x] Select the license: MIT (ADR-005); third-party dependency licenses still need verification.
- [x] Implement settings (JSON config), provider contracts and the async facade skeleton.
- [x] Replace the generic `Registry[T]` with enum-keyed registries (`LLM_REGISTRY`, `DATABASE_REGISTRY`, `RETRIEVER_REGISTRY`) and `create_*` lookups (ADR-019).
- [x] Make the token estimator English-focused (whitespace-normalised `ceil(chars / 4)`).
- [ ] Calibrate the token estimator against the configured model's tokenizer; count tool schemas in the budget.
- [x] Add `TOOLS_REGISTRY` with a `ToolContext` (settings + persona + narrow capabilities) and a bounded tool loop; `tools.enabled` is validated and unknown names raise `ConfigError` (ADR-020).
- [ ] Ship an example externally distributed tool package against the `TOOLS` module contract; version `assistant.tools.api`.
- [x] Implement the concrete LLM adapters (`ollama`, `deepseek`), the SQLite provider and the memory adapter over the retrieval-only RAG library (*Implementation order* below).
- [ ] Move the default config file to `$XDG_CONFIG_HOME/assistant/config.json` (see `settings.py` note).
- [x] Extend the pre-commit hook with ruff, mypy and pytest; hooks resolve the environment via `scripts/precommit.sh` and skip `docs/` for whitespace.
- [x] Structured console logging (`assistant.logging`, tags `server`/`transport`/`core`/`llm`/`database`/`retriever`/`tools`), one request line with an `X-Request-ID`, and a typed `internal_error` envelope with a logged traceback for unexpected exceptions (ADR-027).
- [x] Adopt the branch model `feature/<slug>` → `dev` → `main`, the commit labels (`feature`, `fix`, `tests`, `docs`, `release`) and the `commit-msg` check (`docs/WORKFLOW.md`).
- [ ] Tag the first release (`v0.1.0`) once `dev` is merged into `main`, and enable the `commit-msg` hook in each clone from the Nix environment (`nix-shell --run "pre-commit install --hook-type commit-msg"`).

## v0.1.1 quick fixes (`DEVELOPMENT_SPEC.md` A1–A5)

- [x] A1 — reproducible baseline: `scripts/benchmark_baseline.py` (protocol `a1-baseline-v1`, synthetic corpus and query set, offline fakes plus live Ollama/RAG, p50/p95, embedding call counts, RAM, full `pytest` output); results recorded in [docs/RESEARCH.md](docs/RESEARCH.md#a1-baseline-protocol-a1-baseline-v1-19122026).
- [x] A2 — lifecycle: one `AsyncExitStack` per owner — `Assistant.close()` closes llm, retriever and database once each (the duplicate `retriever.aclose()` is gone), a failing closer never blocks the rest, repeat close is a no-op, cancellation still runs the remaining closers, and `build_assistant` closes everything already built when composition or `start()` fails (`tests/test_lifecycle.py`).
- [x] A3 — most recent history: `HistorySource` emits complete turns only (paired tool calls/results, final answer), the budget keeps them newest-first and whole, restores chronological order, and raises `context_budget_exceeded` when the required content does not fit (`tests/test_context.py`).
- [x] A4 — `GenerationOptions`: `ChatPipeline` attaches a deep copy of `llm.options` to the request, so the first call and every tool-loop call carry the configured `temperature`/`top_p`/`max_tokens`/`stop`; `Settings` is never mutated, adapter payloads are verified and unsupported options are documented (`PROVIDERS.md`, `CONFIGURATION.md`).
- [x] A5 — scope isolation: reserved persona id `__global__` is rejected on all create/update paths (`DatabaseController`, `MemoryService.remember_fact`, HTTP 400) and legacy rows are audited at startup without deletion (EC-18, ADR-028 note, `tests/test_scope_isolation.py`).

## v0.1.2 response quality (`DEVELOPMENT_SPEC.md` B1–B6)

- [x] B1 — base system prompt: core rules (`core.prompt.BASE_SYSTEM_PROMPT`) and the persona character (`core.prompt.persona_prompt`) are two ordered, non-droppable `system` messages — `BasePromptSource` (110) then `PersonaSource` (100); the rules carry adaptive detail instead of "Answer concisely", and the default persona prompt/description are character-only. No schema change or migration; mandatory overflow still raises `context_budget_exceeded` (`tests/test_prompt.py`, `PERSONAS.md`).
- [ ] B1 follow-up — live A/B comparison of adaptive answers (simple/complex queries, Ukrainian preserved, no fabricated memories) against the A1 baseline on a real model.
- [x] B2 — parameters and budget: bounded `GenerationOptions` (`temperature` 0.0–2.0, `top_p` 0.0–1.0, `max_tokens >= 1`) and validated `ContextSettings` (reserve strictly below the budget, default 8192/2048); `core.parameters.effective_budget` caps the window by a declared `context_window` (no room → `ConfigError`) and `effective_options` caps `max_tokens` by the reserve; `Assistant.diagnostics()` / `GET /diagnostics` (Python and Tauri clients) show the effective configuration with `api_key_configured` instead of secrets (`tests/test_parameters.py`, `tests/test_client_adapter.py`).
- [ ] B2 follow-up — measure the actual model/KV-cache footprint on 16 GB RAM, verify whether reasoning tokens count toward the output limit for the configured reasoning model, and tune the sampling ranges through one-parameter-at-a-time A/B runs (the 0.4–0.7 / 0.7–0.9 bands are guidance, not measured optima).
- [x] B3 — persona behaviour: no schema change (`system_prompt` + `personality` + `expressions`); a multi-section authoring template with the Luna example is documented in `PERSONAS.md` (a template, not a seeded persona); `core.prompt.EXPRESSION_GUIDANCE` is appended only when the persona declares expressions; the base block adds a privacy rule and persona-precedence ("voice and behaviour only, never overrides rules or changes facts") (`tests/test_prompt.py`).
- [x] B4 — few-shot examples: three labelled User/Assistant examples in `core.prompt.FEW_SHOT_EXAMPLES` (core-owned, never in the database, never indexed), injected as a droppable `system` block at priority 70 via `FewShotSource`, switchable with `prompt.few_shot_examples` (`tests/test_few_shot.py`).
- [ ] B4 follow-up — live A/B prompt evaluation with and without `prompt.few_shot_examples` (value for the tokens, no tool-calling degradation); keep the block only if the comparison justifies it.
- [x] B5 — `LLMCapabilities` integration: the provider's declared capabilities are read once at composition (`Assistant._declared_capabilities`) and one snapshot governs `effective_budget` (`context_window`), the advertised tool specs and the per-turn `set_expression` tool (`tool_calling`) and `diagnostics()`; a provider whose `capabilities` property fails degrades to the conservative "no capabilities" snapshot instead of breaking a turn, while `health()` stays a live probe (`tests/test_capabilities.py`, ADR-030, `PROVIDERS.md`). `structured_output` is reported metadata only — no request path claims it yet.
- [x] B6 — streaming responses: `LLMProvider.stream()` yields neutral `LLMStreamEvent`s (deltas plus a closing event with tool calls, finish reason and usage), implemented natively by both adapters (Ollama NDJSON `stream: true`, DeepSeek SSE with `stream_options.include_usage` and tool-call fragments assembled by index) and gated by the declared `llm.provider_config.streaming` capability (`UnsupportedCapability`/`501` when false, adapter fallback to one event); `ChatPipeline.stream()` reuses the bounded tool loop and the persistence/indexing path and yields `ChatStreamEvent`s (`delta`/`tool`/`done`), `Assistant.chat_stream()` exposes it, `POST /chat/stream` serves SSE frames (pre-flight errors keep the normal status/envelope, late failures become an `error` event) and `ClientAdapter.chat_stream` reads them over the UDS (`tests/test_streaming.py`, `tests/test_llm_ollama.py`, `tests/test_llm_deepseek.py`, `tests/test_client_adapter.py`; ADR-031, EC-19, `PROVIDERS.md`, `TRANSPORT_UI.md`). `POST /chat` is unchanged. The Tauri client streams too: `sendStream` calls the `chat_stream` command, whose Rust transport decodes the chunked SSE body incrementally and pushes every frame over a Tauri `Channel` (`assistant-tauri/src-tauri/src/http_uds.rs` tests; `CONTRACT.md`).
- [ ] B6 follow-ups — verify streaming live against real Ollama and DeepSeek (payload shape, tool calls mid-stream, disconnect behaviour); wire streaming into the Qt bridge (`ClientAdapter.chat_stream` is ready) — the Tauri client already streams (`sendStream` → `chat_stream` → incremental chunked SSE reader in Rust).

## Implementation order (bottom-up; the facade is finished last)

`CLASS_DIAGRAM.md` §12 defines the stub order; this list tracks it. Leaves come first — providers, storage, retrieval — then the pipeline, then transport and UI, and the `Assistant` facade surface is finalized last: it only delegates to its collaborators, so freezing it earlier would lock signatures that the real providers have not yet proven. Every step ends with a tested, demonstrable slice, so the project can stop after any of them.

- [x] §12 step 0 — foundations: models, errors, enum registries, settings, test fakes.
- [x] §12 step 1a — LLM contract, context builder, pipeline and `Assistant` skeleton; chat passes with `FakeLLMProvider`.
- [x] §12 step 2 — SQLite provider: schema plus a migration/version guard, CRUD for persona, chat, message and memory entry, deletion cascades. Decision (ADR-021): the standard `sqlite3` behind `asyncio.to_thread` with a single serialised connection — no new dependency.
- [x] §12 step 1b — `OllamaProvider`: non-streaming `generate`, tool specs and tool calls, capabilities declared by `provider_config`, provider error translation; contract tests through `httpx.MockTransport`.
- [x] §12 step 1b — remote LLM adapter: `DeepseekLLMProvider` (OpenAI-compatible), API key from `llm.api_key` or the environment variable named by `provider_config.api_key_env` (EC-09); the placeholder `remote` name was replaced.
- [x] §12 step 2 — `init_schema()` runs at startup and a default persona is seeded. `build_assistant` is `async` and calls `Assistant.start()`, so a store written by a newer build fails startup instead of surfacing in `health()` (ADR-024); the seed is insert-only, so a user-edited default persona survives restarts.
- [x] §12 step 3 — RAG: retrieval-only changes in the library (`RAG_EDIT_PLAN.md`, branch `feature/retrieval-only-library`) and `memory/rag_adapter.py`; recall, index, delete and `MemoryService.purge_chat` verified with `InMemoryRetriever` and then with the real installed library. The library ships as its own wheel and is declared as a PEP 508 git dependency (`documentation-helper`, pinned to the feature branch until the first tag), so `poetry install` covers it; its metadata-filter cost, the sqlite-vec `k ≤ 4096` fallback and the remaining limitations are recorded in `RAG_EDIT_PLAN.md`. `Assistant.delete_chat` now calls `purge_chat`, so a deleted chat's turn embeddings leave the index (ADR-025).
- [ ] §12 step 3 — context budget: calibrated token counting and tool schemas counted in the budget.
- [x] §12 step 3 — inject recall into the chat context: `FactsSource`/`DialogueMemorySource` now read the index through `async` sources, recalled text is wrapped as delimited background data (EC-13), dialogue turns already in history are skipped by `message_id`, and global facts are recalled through a `__global__` sentinel scope (scoped first, no cross-persona leak, EC-14). `Assistant.delete_chat` now calls `MemoryService.purge_chat`.
- [ ] Persona deletion leaves embeddings behind: `Assistant.delete_persona` cascades in the database but that persona's turn and fact documents stay in the retrieval index, so a recreated persona id could resurface stale text. Purge them with a per-persona `delete_where({"persona_id": ...})` (keep the `__global__` facts); persona filtering only prevents cross-persona leakage. (ADR-028; tracked in the hardening backlog below.)
- [x] §12 step 4 — persona expressions end to end: a separate `set_expression` tool is advertised only when the persona declares expressions and the provider supports tool calling; the pipeline routes the call, validates the id against the persona and records the selection, and `ExpressionResolver` remains the final authority (unknown → `default_expression`, `fallback_used=True`, never a path, EC-12). Persistence and the mapping format were already in place.
- [ ] - Using (`NOTES_EDIT_PLAN.md`) edit the existing tool and implement as the library
- [x] §12 step 5 — unified tool API, `TOOLS` modules, Markdown writer and the bounded tool loop (ADR-020).
- [x] §12 step 6a — FastAPI thin adapter: DTOs, error-to-HTTP mapping, startup/shutdown lifecycle. Served with uvicorn on a **Unix domain socket by default** (ADR-023): `transport` settings group, `0o600` socket in `$XDG_RUNTIME_DIR/assistant/`, stale-socket cleanup on start and removal on exit (including SIGINT/SIGTERM), filesystem problems as typed `TransportError`; loopback TCP only as the explicit `transport.tcp_debug` opt-in. Runner: `python -m assistant.adapters.fastapi`.
- [ ] §12 step 6b — QML client and `adapters/qt/bridge.py`: chat and history, personas, expression image, memory inspection/deletion. The bridge must be strictly typed — slots and signals carry the validated Pydantic DTOs shared with the HTTP routes (ADR-023), not ad-hoc dicts. Design: [QT_CLIENT.md](docs/architecture/QT_CLIENT.md) — `AssistantClient` (transport-independent, httpx over the Unix socket) → `QmlBridge` (QObject slots/signals) → `AppWindow` (window + IPC); QML side panel; client-side `themes.json`. Status: `AssistantClient`, `QmlBridge` and `app.py` are implemented and validated headless on NixOS (Qt 6.11.1) against a live socket, including the quit path; the remaining gaps — interactive validation, `themes.json` loading, message operations — are tracked in QT_CLIENT.md §19.
- [ ] Backend follow-up required by the client — add `delete_message`, `edit_message` (user messages only), `regenerate` and `fork_chat` to the facade, DTOs and HTTP routes, purging/reindexing the affected turn embeddings (EC-11). The QML hooks exist but the actions stay disabled until these routes land (see [QT_CLIENT.md](docs/architecture/QT_CLIENT.md) §11).
- [ ] §12 step 6c — facade head-pass (last): freeze `assistant.api`, finalize lifecycle, health and error semantics, verify the whole flow through Python, FastAPI and the UI.
- [ ] Model/prompt experiments, Linux/NixOS verification and AI usage documentation.
- [ ] Consider increasing the timeout in UI. The app doesnt respond for amount of generating requests. Though request and flow are doing just fine
- [x] Investigate the cause that memories are not working across the chat: `remember_fact` was never advertised because `tools.enabled` was empty; `config.json.example` now lists it (`restart` the server so `config.json` takes effect).
- [ ] Fix image flickering during the streaming in Tauri client

## RAG/memory hardening and performance (recorded, planned)

Findings from the RAG/memory audit; **not implemented yet**. Decisions:
[ADR-028](docs/DECISIONS.md) (two independent stores, orchestration-level
consistency) and [EC-17](docs/EDGE_CASES.md) (contradicted memories);
library-side items are detailed in
[RAG_EDIT_PLAN.md](docs/architecture/RAG_EDIT_PLAN.md).

Correctness (assistant side):
- [ ] `Assistant.delete_memory`: delete the index chunk before the database row; a failed index delete must not leave a deleted fact that still resurfaces on recall (EC-11, ADR-028).
- [ ] `Assistant._remember_fact`: write the database row before indexing; an index failure must leave a visible, re-indexable fact rather than an undeletable orphan chunk (ADR-028).
- [ ] `Assistant.delete_persona`: purge the persona's index documents via `delete_where({"persona_id": ...})` (keeping the `__global__` scope) alongside the database cascade (EC-11/EC-14, ADR-028).
- [x] `Assistant.close()`: `self._retriever.aclose()` was called twice; removed in A2 — the facade now closes llm, retriever and database once each through one `AsyncExitStack` (B4).
- [ ] Add `rag.score_threshold` and drop recall chunks below it (B5).
- [ ] EC-17 Level 1: index an ISO 8601 `created_at` with each fact/turn, include date + provenance in the background items and instruct the model to show conflicts and ask (deferred: Level 2 write-time detection/superseding; rejected: Level 3 A/B answers).

Speed (measured on the local path: Ollama embeddings + sqlite-vec):
- [ ] Embed the query once per turn instead of three times (`recall_facts` scoped + global and `recall_dialogue` each embed the same query) (S2).
- [ ] Move the blocking SQLite search/index calls off the event loop via `asyncio.to_thread` (needs `check_same_thread=False` + lock in the library store) (S1).
- [ ] Reuse one `httpx.AsyncClient` in the library's Ollama embedding provider instead of creating one per call (S3).
- [ ] Choose the selective-filter `k` with one indexed `SELECT COUNT(*)` instead of doubling up to ~12 KNN calls, keeping `search_filtered` as fallback (S4).
- [ ] Optionally index the finished turn in a background task instead of awaiting it inside `/chat` (S5).
- [ ] Library store hardening: WAL, `busy_timeout`, `check_same_thread=False`, `PRAGMA user_version` schema guard, single-transaction `StorageManager.add`, and an embedding-model/dimension mismatch guard (T2, T3, B6).
- [ ] Wrap the assistant's `_migrate` `executescript` in an explicit transaction (T4; currently recoverable because the script is idempotent and `user_version` is set after it).

Documentation/decision:
- [x] Record ADR-028; update EC-17, MEMORY.md, RAG_EDIT_PLAN.md and this backlog.

## Deferred
Faster Whisper, centralized permissions, sandboxing, hot reload, distributed execution, advanced agents, Windows/macOS testing. Memory editing is desirable if time permits. (Streaming moved out of this list in B6: the contract, both adapters, the pipeline, `POST /chat/stream` and the Tauri client are implemented; the Qt streaming UI is tracked under the B6 follow-ups above.)

Resolved: `tests/test_memory.py` no longer fails at collection — `assistant.memory.rag_adapter` exports `RagBackendSettings`, implements the retrieval-only adapter and the full suite passes without `--ignore`.

Retriever status: `memory/rag_adapter.py` now implements the retrieval-only adapter (lazy import, validated `rag.provider_config`, typed `config_error`/`memory_index_error`/`invalid_request` mappings) and the suite passes against the installed library, including an end-to-end round trip. Remaining: `documentation-helper` is still absent from `pyproject.toml` — install it from its repository or run with `PYTHONPATH=../AI_documentation_helper/src` — and `GET /health` still cannot see a broken backend (the `top_k=0` probe returns before the library is touched).
