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

Accepted means a stated project direction, not a claim of implementation. For substantial decisions, create a separate file under `docs/decisions/` and link it here.

### ADR-018 note

This repository uses **FastAPI** as a thin transport adapter over the transport-independent `Assistant` facade (consistent with ADR-009 and `architecture/TRANSPORT_UI.md`). The proposal in `architecture/CLASS_DIAGRAM.md` (revision 2) to *remove FastAPI* applies to the **RAG library project** `/home/daniel/Projects/AI_documentation_helper`, which this project consumes as a library. The RAG library must expose retrieval only (never generation); the concrete edits are recorded in the [RAG edit plan](architecture/RAG_EDIT_PLAN.md).

### ADR-019 note

Provider names are plain `StrEnum`s (`LLMProviderName`, `DatabaseProviderName`, `RetrieverName`) and a registry is an ordinary dict in `src/assistant/bootstrap.py` (`LLM_REGISTRY`, `DATABASE_REGISTRY`, `RETRIEVER_REGISTRY`) mapping each name to a `Callable[[Settings], Provider]`. The generic `Registry[T]` class was removed: the enum documents the accepted names, the dict literal is the registration, and `create_llm` / `create_database` / `create_retriever` keep the EC-01 behaviour of raising `ConfigError` listing the registered names. A `TOOLS_REGISTRY` is deferred until the tool loop, because `RememberFactTool` needs the `MemoryService` (a small `ToolContext`); see `TODO.md`. Provider-name enums are the single source of truth for configuration: `config.json` values must match an enum member or startup fails with `ConfigError`.

## Decision record template

- ID and title
- Status: Proposed / Accepted / Superseded / Rejected
- Context and problem
- Alternatives considered
- Decision and rationale
- Consequences and limitations
- Verification and implementation reference

Never invent dates or commit hashes. Preserve superseded decisions and link replacements.
