# Decisions

**Purpose:** track significant decisions and keep implementation aligned with architecture.

| Decision ID | Short description | Status | Implementation date / commit | Active |
|---|---|---|---|---|
| ADR-001 | Linux-first; Windows/macOS outside initial test scope | Accepted | Pending | Yes |
| ADR-002 | Configuration-driven, provider-independent modular design | Accepted | Pending | Yes |
| ADR-003 | Defer centralized permission policy and sandboxing | Accepted | Pending | Yes |
| ADR-004 | Human-directed AI-assisted TDD | Accepted | Pending | Yes |
| ADR-005 | MIT license | Accepted | Pending | Yes |
| ADR-006 | Application-first modular monolith | Accepted | Pending | Yes |
| ADR-007 | Global Pydantic Settings at startup; core may access settings | Accepted | Pending | Yes |
| ADR-008 | Simple factories and protocols for replaceable providers | Accepted | Pending | Yes |
| ADR-009 | Transport-independent facade; async-first orchestration | Accepted | Pending | Yes |
| ADR-010 | RAG retrieval boundary; LLM, DB and RAG included by default | Accepted | Pending | Yes |
| ADR-011 | SQLite default; Database Controller, Factory and Provider | Accepted | Pending | Yes |
| ADR-012 | DB-backed personas with personality and expression-image mapping; no separate roles | Accepted | Pending | Yes |
| ADR-013 | Streaming and Faster Whisper deferred | Accepted | Pending | Yes |
| ADR-014 | Hybrid memory with automatic turn indexing and explicit facts | Proposed | Pending | No |
| ADR-015 | Unified pipeline with optional bounded tool calling | Proposed | Pending | No |
| ADR-016 | Model-selected validated expression trigger | Proposed | Pending | No |
| ADR-017 | Memory inspection/deletion UI; editing desirable | Proposed | Pending | No |
| ADR-018 | FastAPI remains the transport adapter in this repository; the RAG library project (consumed as a library) exposes a retrieval-only API | Accepted | Pending | Yes |
| ADR-019 | Enum-keyed provider registries with factory lookups instead of a generic `Registry[T]` | Accepted | Pending | Yes |
| ADR-020 | Unified tool API (`Tool`/`ToolContext`/`ToolResult`) and tools distributed as independent `TOOLS` modules | Accepted | Pending | Yes |
| ADR-021 | SQLite persistence through the standard-library `sqlite3` behind `asyncio.to_thread`, with `PRAGMA user_version` migrations and a newer-schema guard | Accepted | Pending | Yes |
| ADR-022 | Two concrete LLM adapters (Ollama, DeepSeek) with vendor settings in `llm.provider_config` and capabilities declared by configuration | Accepted | Pending | Yes |
| ADR-023 | FastAPI stays the transport adapter; uvicorn serves it on a Unix domain socket by default and the Qt bridge uses the same validated DTOs | Accepted | Pending | Yes |
| ADR-024 | Startup owns schema migration and the default-persona seed: `build_assistant` is async, `Assistant.start()` fails fast, the seed is insert-only | Accepted | Pending | Yes |

Accepted means a stated project direction, not a claim of implementation. For substantial decisions, create a separate file under `docs/decisions/` and link it here.

### ADR-018 note

This repository uses **FastAPI** as a thin transport adapter over the transport-independent `Assistant` facade (consistent with ADR-009 and `architecture/TRANSPORT_UI.md`). The proposal in `architecture/CLASS_DIAGRAM.md` (revision 2) to *remove FastAPI* applies to the **RAG library project** `/home/daniel/Projects/AI_documentation_helper`, which this project consumes as a library. The RAG library must expose retrieval only (never generation); the concrete edits are recorded in the [RAG edit plan](architecture/RAG_EDIT_PLAN.md).

### ADR-019 note

Provider names are plain `StrEnum`s (`LLMProviderName`, `DatabaseProviderName`, `RetrieverName`, `ToolName`) and a registry is an ordinary dict in `src/assistant/bootstrap.py` (`LLM_REGISTRY`, `DATABASE_REGISTRY`, `RETRIEVER_REGISTRY`, `TOOLS_REGISTRY`) mapping each name to a factory. Providers use `Callable[[Settings], Provider]`; tools use `Callable[[], Tool]` because they are constructed empty and receive everything they may use in `ToolContext` (ADR-020). The generic `Registry[T]` class was removed: the enum documents the accepted names, the dict literal is the registration, and `create_llm` / `create_database` / `create_retriever` keep the EC-01 behaviour of raising `ConfigError` listing the registered names (`assistant.tools.loader.build_tools` does the same for tool names). Provider-name enums are the single source of truth for configuration: `config.json` values must match an enum member or startup fails with `ConfigError`.

### ADR-020 note

Tools live behind one API (`src/assistant/tools/api.py`): a `Tool` needs `name`, `description`, `args_model` (Pydantic) and `async execute(args, context)`; `ToolContext` is built per chat turn by `Assistant._tool_context` and exposes the settings, the persona id and narrow capabilities (currently `remember(text, persona_id)`) instead of services. This keeps tools free of `DatabaseController`, `MemoryService` and provider imports, so a tool package depends on `assistant.tools.api` only. Distribution: a module exports `TOOLS: Sequence[Tool]`, and `tools.modules` in configuration lists the import paths; `assistant/tools/loader.py` imports them, validates each tool and raises `ConfigError` (`invalid_tool_module`, `invalid_tool`, `unknown_tool`, `duplicate_tool`). Import paths are explicit configuration — no directory scanning or entry-point discovery — and `ToolRegistry.register` rejects duplicate names so a module cannot shadow a built-in. The pipeline advertises specs only when `llm.capabilities.tool_calling` is true, appends assistant tool-call and `Role.tool` messages to the history, bounds the loop with `tools.max_iterations` and reports every call as a `ToolEvent`; the previous `tools/protocol.py` was replaced, not kept as an alias. See `architecture/TOOLS.md`.

### ADR-021 note

`SQLiteProvider` (`src/assistant/persistence/sqlite.py`) is the only module that issues SQL; the core sees `DatabaseProvider` only. Context: the alternative was `aiosqlite`, a new dependency whose only benefit is an async interface over the same synchronous engine. Decision: keep the standard-library `sqlite3` and run every operation in a worker thread with `asyncio.to_thread`, serialising access through one `asyncio.Lock` over a lazily opened connection (`check_same_thread=False`, autocommit, `PRAGMA foreign_keys = ON`, WAL for file databases). Consequences: no new dependency, the provider stays `async`, and throughput is bounded by one connection — acceptable while a single user drives one assistant; a pool can replace the lock without changing the protocol. Schema versioning uses `PRAGMA user_version`: migrations are applied in order on open, and a database whose version exceeds the build's is refused with `StorageError` rather than modified (EC-07). Deletion cascades through `ON DELETE CASCADE` so personas, chats, messages and memory entries cannot resurface (EC-11). Message order is a per-chat `seq` computed as `MAX(seq) + 1` inside the insert statement, so concurrency cannot produce duplicate or out-of-order history; `get_messages(limit)` returns the newest `limit` rows oldest-first. Corrupted columns (JSON, role, timestamp) raise `StorageError`, never `ValueError` or a driver exception. Verification: `tests/test_sqlite_provider.py`.

### ADR-022 note

Two LLM adapters implement the same `LLMProvider` contract: `OllamaProvider` (non-streaming `POST {url}/api/chat`) and `DeepseekLLMProvider` (OpenAI-compatible `POST {url}/chat/completions`). Registry names are `ollama` and `deepseek`; the placeholder `remote` name and module were removed rather than kept as an alias, because the enum is the single source of truth for configuration (ADR-019). Every vendor value lives in `llm.provider_config` and is validated by the adapter's own Pydantic model (`OllamaConfig`, `DeepseekConfig`): adding an adapter therefore never changes `LLMSettings`, which lost its Ollama-specific `url` field. Capabilities are declared, not probed: `provider_config.tool_calling`, `context_window` and `structured_output` are reported through `LLMCapabilities`, so startup performs no network call and an unreachable server cannot delay configuration errors. Secrets follow EC-09: DeepSeek reads `llm.api_key` first and otherwise the environment variable named by `provider_config.api_key_env`, raising `ConfigError` at construction when both are missing; the key is a `SecretStr` and error messages never echo headers. Transport failures map to the EC-02 types (`ProviderTimeout`, `ProviderUnavailable`, `ProviderError`) and unusable bodies to `InvalidProviderResponse`; core-only fields such as `available_expressions` are never forwarded to the vendor. Contract tests replace the transport with `httpx.MockTransport`, so no server or new dependency is needed (`tests/test_llm_ollama.py`, `tests/test_llm_deepseek.py`). Streaming remains deferred (ADR-013).

### ADR-023 note

**FastAPI is not going away.** ADR-018 keeps it as the thin transport adapter over the transport-independent `Assistant` facade; the "remove FastAPI" proposal referenced in ADR-018 belongs to the RAG library project, not to this repository, and is superseded here. Context: `TRANSPORT_UI.md` left the IPC mechanism open (Unix socket versus loopback HTTP). Decision: uvicorn serves the ASGI app over a **Unix domain socket by default**, so no TCP port is opened and no unauthenticated service is reachable from the network; loopback TCP stays only as an explicit opt-in for debugging. Consequences: socket lifecycle is startup/shutdown work (path from the `transport` settings group, restrictive permissions, stale-socket cleanup on start, removal on exit, filesystem errors surfaced as typed errors instead of a traceback); test clients use an `httpx` UDS transport instead of a canned URL; and packaging must not assume a port. The Qt client reaches the backend through a **strictly typed bridge** — request and response payloads are the validated Pydantic DTOs shared with the HTTP routes, never ad-hoc dictionaries — so a contract change breaks type checking or a contract test instead of drifting silently between QML and the backend. Implemented for the HTTP side in §12 step 6a: `adapters/fastapi/server.py` binds the socket itself (uvicorn keeps an existing mode and defaults to `0o666`, which is too permissive), sets `transport.socket_mode` under `umask(0o777)`, verifies the result, hands the pre-bound socket to `server.run(sockets=[...])` and removes the file on exit; a live listener on the path raises `TransportError` instead of being hijacked, and SIGINT/SIGTERM request a shutdown instead of killing the process so cleanup runs. Every code that crosses the facade is mapped to an HTTP status and the shared `ErrorResponse` envelope in `adapters/fastapi/http_errors.py`, so the bridge can reuse the codes. Verification: `tests/test_transport_socket.py` (lifecycle, permissions, stale/live/non-socket conflicts, TCP refusal) and `tests/test_fastapi_transport.py` (routes, error mapping and a full chat over a real socket with fake providers); the bridge itself is step 6b.

### ADR-024 note

Context: the SQLite provider opened and migrated lazily, so a store written by a newer build surfaced as a degraded `health()` report instead of a failed start, and nothing created a persona — a brand-new installation had no chat target. Decision: startup owns both. `build_assistant` is `async` and finished by calling `Assistant.start()`, which runs `DatabaseController.init_schema()` and then seeds `core.personas.default_persona()`; startup failures are therefore `StorageError` (EC-07: a newer `PRAGMA user_version` is refused, never modified) raised *before* the process reports itself healthy, and the half-built facade is closed so the connection and the HTTP client are not leaked. Seeding is insert-only (`DatabaseController.ensure_persona` → `provider.get_persona` then `upsert_persona` only when absent), so a user-edited default persona is never overwritten by a restart, and a deleted one comes back — the alternative, a `CREATE`-time event, is not needed because `INSERT OR IGNORE` semantics already make the operation idempotent. Consequence: everything that composes the application (the CLI runner, the FastAPI lifespan, future tests) goes through `build_assistant`, and any caller that previously relied on a synchronous factory now awaits it. The persona id is a stable `DEFAULT_PERSONA_ID` (`"default"`) rather than a random UUID so configuration and clients can refer to it; expression images stay empty and fall back to the safe default. Verification: `tests/test_bootstrap.py` (fresh store migrated and seeded, seed idempotent and edit-preserving, newer schema fails startup, facade closed on failure).

## Decision record template

- ID and title
- Status: Proposed / Accepted / Superseded / Rejected
- Context and problem
- Alternatives considered
- Decision and rationale
- Consequences and limitations
- Verification and implementation reference

Never invent dates or commit hashes. Preserve superseded decisions and link replacements.
