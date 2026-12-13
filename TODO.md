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
- [ ] Persona deletion leaves embeddings behind: `Assistant.delete_persona` cascades in the database but that persona's turn and fact documents stay in the retrieval index, so a recreated persona id could resurface stale text. Purge them with a per-persona `delete_where({"persona_id": ...})` (keep the `__global__` facts); persona filtering only prevents cross-persona leakage.
- [x] §12 step 4 — persona expressions end to end: a separate `set_expression` tool is advertised only when the persona declares expressions and the provider supports tool calling; the pipeline routes the call, validates the id against the persona and records the selection, and `ExpressionResolver` remains the final authority (unknown → `default_expression`, `fallback_used=True`, never a path, EC-12). Persistence and the mapping format were already in place.
- [ ] - Using (`NOTES_EDIT_PLAN.md`) edit the existing tool and implement as the library
- [x] §12 step 5 — unified tool API, `TOOLS` modules, Markdown writer and the bounded tool loop (ADR-020).
- [x] §12 step 6a — FastAPI thin adapter: DTOs, error-to-HTTP mapping, startup/shutdown lifecycle. Served with uvicorn on a **Unix domain socket by default** (ADR-023): `transport` settings group, `0o600` socket in `$XDG_RUNTIME_DIR/assistant/`, stale-socket cleanup on start and removal on exit (including SIGINT/SIGTERM), filesystem problems as typed `TransportError`; loopback TCP only as the explicit `transport.tcp_debug` opt-in. Runner: `python -m assistant.adapters.fastapi`.
- [ ] §12 step 6b — QML client and `adapters/qt/bridge.py`: chat and history, personas, expression image, memory inspection/deletion. The bridge must be strictly typed — slots and signals carry the validated Pydantic DTOs shared with the HTTP routes (ADR-023), not ad-hoc dicts. Design: [QT_CLIENT.md](docs/architecture/QT_CLIENT.md) — `AssistantClient` (transport-independent, httpx over the Unix socket) → `QmlBridge` (QObject slots/signals) → `AppWindow` (window + IPC); QML side panel; client-side `themes.json`. Status: `AssistantClient`, `QmlBridge` and `app.py` are implemented and validated headless on NixOS (Qt 6.11.1) against a live socket, including the quit path; the remaining gaps — interactive validation, `themes.json` loading, message operations — are tracked in QT_CLIENT.md §19.
- [ ] Backend follow-up required by the client — add `delete_message`, `edit_message` (user messages only), `regenerate` and `fork_chat` to the facade, DTOs and HTTP routes, purging/reindexing the affected turn embeddings (EC-11). The QML hooks exist but the actions stay disabled until these routes land (see [QT_CLIENT.md](docs/architecture/QT_CLIENT.md) §11).
- [ ] §12 step 6c — facade head-pass (last): freeze `assistant.api`, finalize lifecycle, health and error semantics, verify the whole flow through Python, FastAPI and the UI.
- [ ] Model/prompt experiments, Linux/NixOS verification and AI usage documentation.

## Deferred
Streaming, Faster Whisper, centralized permissions, sandboxing, hot reload, distributed execution, advanced agents, Windows/macOS testing. Memory editing is desirable if time permits.

Known defect, unrelated to the client: `tests/test_memory.py` fails at collection with `ImportError: cannot import name 'RagBackendSettings' from 'assistant.memory.rag_adapter'` (it still targets the old `documentation_helper` RAG surface, which the memory refactor replaced). Reproduces at HEAD in both `.venv` and the Nix shell; run the suite with `--ignore=tests/test_memory.py` until the module is rewritten or removed.

Retriever skeleton versus the documents: `memory/rag_adapter.py` raises `NotImplementedError` from every method, `documentation-helper` is absent from `pyproject.toml`, and [RAG_EDIT_PLAN.md](docs/architecture/RAG_EDIT_PLAN.md) calls itself "plan only", while `MEMORY.md` ("Memory policy (implemented)", "RAG adaptation"), the Foundation item and §12 step 3 claim a working library integration. Measured against the current tree: `GET /health` reports `retriever_ok: false`, and `POST /chat`, `POST /memories` and `DELETE /chats/{id}` return the typed `500 internal_error` envelope naming `RagRetriever.<method>`; the server logs the full traceback (ADR-027). The README carries a status note; the architecture documents still need aligning (or the adapter implementing). The related follow-up is resolved: unexpected exceptions now map to `internal_error` instead of Starlette's bare `500`.
