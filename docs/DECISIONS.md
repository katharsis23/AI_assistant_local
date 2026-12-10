# Decisions

**Purpose:** track significant decisions and keep implementation aligned with architecture.

| Decision ID | Short description | Status | Implementation date / commit | Active |
|---|---|---|---|---|
| ADR-001 | Linux-first; Windows/macOS outside initial test scope | Accepted | Pending | Yes |
| ADR-002 | Configuration-driven, provider-independent modular design | Accepted | Pending | Yes |
| ADR-003 | Defer centralized permission policy and sandboxing | Accepted | Pending | Yes |
| ADR-004 | Human-directed AI-assisted TDD | Accepted | Pending | Yes |
| ADR-005 | MIT or GPL license selection | Proposed | Pending | No |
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

Accepted means a stated project direction, not a claim of implementation. For substantial decisions, create a separate file under `docs/decisions/` and link it here.

### ADR-018 note

This repository uses **FastAPI** as a thin transport adapter over the transport-independent `Assistant` facade (consistent with ADR-009 and `architecture/TRANSPORT_UI.md`). The proposal in `architecture/CLASS_DIAGRAM.md` (revision 2) to *remove FastAPI* applies to the **RAG library project** `/home/daniel/Projects/AI_documentation_helper`, which this project consumes as a library. The RAG library must expose retrieval only (never generation); the concrete edits are recorded in the [RAG edit plan](architecture/RAG_EDIT_PLAN.md).

### ADR-019 note

Provider names are plain `StrEnum`s (`LLMProviderName`, `DatabaseProviderName`, `RetrieverName`, `ToolName`) and a registry is an ordinary dict in `src/assistant/bootstrap.py` (`LLM_REGISTRY`, `DATABASE_REGISTRY`, `RETRIEVER_REGISTRY`, `TOOLS_REGISTRY`) mapping each name to a factory. Providers use `Callable[[Settings], Provider]`; tools use `Callable[[], Tool]` because they are constructed empty and receive everything they may use in `ToolContext` (ADR-020). The generic `Registry[T]` class was removed: the enum documents the accepted names, the dict literal is the registration, and `create_llm` / `create_database` / `create_retriever` keep the EC-01 behaviour of raising `ConfigError` listing the registered names (`assistant.tools.loader.build_tools` does the same for tool names). Provider-name enums are the single source of truth for configuration: `config.json` values must match an enum member or startup fails with `ConfigError`.

### ADR-020 note

Tools live behind one API (`src/assistant/tools/api.py`): a `Tool` needs `name`, `description`, `args_model` (Pydantic) and `async execute(args, context)`; `ToolContext` is built per chat turn by `Assistant._tool_context` and exposes the settings, the persona id and narrow capabilities (currently `remember(text, persona_id)`) instead of services. This keeps tools free of `DatabaseController`, `MemoryService` and provider imports, so a tool package depends on `assistant.tools.api` only. Distribution: a module exports `TOOLS: Sequence[Tool]`, and `tools.modules` in configuration lists the import paths; `assistant/tools/loader.py` imports them, validates each tool and raises `ConfigError` (`invalid_tool_module`, `invalid_tool`, `unknown_tool`, `duplicate_tool`). Import paths are explicit configuration — no directory scanning or entry-point discovery — and `ToolRegistry.register` rejects duplicate names so a module cannot shadow a built-in. The pipeline advertises specs only when `llm.capabilities.tool_calling` is true, appends assistant tool-call and `Role.tool` messages to the history, bounds the loop with `tools.max_iterations` and reports every call as a `ToolEvent`; the previous `tools/protocol.py` was replaced, not kept as an alias. See `architecture/TOOLS.md`.

## Decision record template

- ID and title
- Status: Proposed / Accepted / Superseded / Rejected
- Context and problem
- Alternatives considered
- Decision and rationale
- Consequences and limitations
- Verification and implementation reference

Never invent dates or commit hashes. Preserve superseded decisions and link replacements.
