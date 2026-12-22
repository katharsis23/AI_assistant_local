# Class diagram and module skeleton (revision 2)

**Status:** proposal for review. Nothing here is an accepted decision until it is recorded in `DECISIONS.md`. Items marked **[NEW]** go beyond the current docs.

> **Scope note — FastAPI stays in this repository.** This revision's proposal to
> *remove FastAPI and expose a typed Python API* describes changes to the
> **RAG library project** (`/home/daniel/Projects/AI_documentation_helper`), which
> is consumed here as a library. **In this repository FastAPI remains the transport
> adapter** (see ADR-009 and ADR-018). The `Assistant` facade, `ChatPipeline`,
> contracts, providers, models, registries and the RAG-library change plan (§8)
> remain valid here; §2 (typed API as the *only* public surface) and the
> "remove FastAPI" wording in §11/§12 are **out of scope for this repository**.
> A FastAPI adapter (an `adapters/fastapi/` package next to `adapters/qt/`) replaces
> the typed-API-as-only-surface idea, and uvicorn serves it over a Unix domain
> socket by default (ADR-023).

## 0. What changed in this revision

Developer inputs taken into account:

| Input | Effect on this document |
|---|---|
| Hybrid memory is acceptable (ADR-014) | Treated as the working policy. Still open: sync vs background indexing, and what happens when RAG is unavailable (see §10). |
| Thesis, not a toy: build **modularly** and extend later, in the spirit of **Open/Closed** | New §9 lists the extension seams. Registries, `ContextSource` and per-adapter settings replace `if/elif` factories. |
| RAG must **only retrieve**, never generate, inside the assistant | `Retriever.retrieve()` is the single entry point. §8 states what to add to the RAG library. |

Consequences for existing docs are collected in §11. In particular `ARCHITECTURE.md`, `OVERVIEW.md`, `TRANSPORT_UI.md`, `TODO.md` and `DEV_RULES.md` rule 7 still mention FastAPI — that is intentional (ADR-018, ADR-023): FastAPI stays, and the IPC change is the Unix domain socket.

Rules from `DEV_RULES.md` that still shape the design:

- `typing.Protocol` only at real replacement boundaries: **LLMProvider, DatabaseProvider, Retriever, Tool, ContextSource**.
- Pydantic `BaseModel` for all data crossing a boundary.
- No DI container; one composition root.
- No provider-specific types in core.

---

## 1. Layers and allowed imports

```mermaid
flowchart TD
    subgraph adapters [Adapters - optional, outside the core]
        QML[Qt/QML client] --> BR[QmlBridge]
        CLI[Scripts / CLI]
        TST[Tests]
        FUT[Future adapters: HTTP, etc.]
    end
    subgraph api [Public API: assistant.api]
        FAC[Assistant + DTOs + errors]
    end
    subgraph app [Application internals]
        PIPE[ChatPipeline]
        CTX[ContextBuilder + ContextSources]
        MEM[MemoryService]
        TOOLS[ToolExecutor / ToolRegistry]
        EXPR[ExpressionResolver]
        DBC[DatabaseController]
    end
    subgraph contracts [Contracts: Protocols + Pydantic models]
        LLMP[[LLMProvider]]
        DBP[[DatabaseProvider]]
        RET[[Retriever]]
        TOOLP[[Tool]]
    end
    subgraph impl [Concrete adapters]
        OLL[OllamaProvider]
        DS[DeepseekLLMProvider]
        SQL[SQLiteProvider]
        RAG[RagRetriever]
        MD[MarkdownWriterTool]
    end
    CFG[Settings]
    BOOT[bootstrap.py: registries + build_assistant]

    BR --> FAC
    CLI --> FAC
    TST --> FAC
    FUT -.-> FAC
    FAC --> PIPE
    FAC --> DBC
    FAC --> MEM
    PIPE --> CTX & MEM & TOOLS & EXPR & DBC
    PIPE --> LLMP
    DBC --> DBP
    MEM --> RET
    TOOLS --> TOOLP
    OLL & DS -.implements.-> LLMP
    SQL -.implements.-> DBP
    RAG -.implements.-> RET
    MD -.implements.-> TOOLP
    BOOT --> CFG
    BOOT --> impl
    BOOT --> FAC
```

**Rules**

1. Adapters import only from `assistant.api`.
2. Application code imports only `contracts`, models and `Settings`.
3. Only `bootstrap.py` imports concrete adapters from `impl`.
4. No Qt, HTTP or SQLite types appear in `api` or `app`.

These rules can be enforced by one architecture test (a pytest that parses imports, or `import-linter`). This is optional, but it is a good thesis artefact.

---

## 2. Public API **[NEW]**

This replaces the FastAPI layer. The API is the single, documented, typed surface of the backend. Every adapter (Qt bridge, scripts, tests, a future HTTP server) uses only this.

```mermaid
classDiagram
direction LR

class Assistant {
    +chat(request ChatRequest) ChatResult
    +create_chat(persona_id str) Chat
    +list_chats() list~Chat~
    +get_history(chat_id str, limit int) list~StoredMessage~
    +delete_chat(chat_id str) None
    +list_personas() list~Persona~
    +get_persona(persona_id str) Persona
    +save_persona(persona Persona) Persona
    +delete_persona(persona_id str) None
    +list_memories(persona_id Optional~str~) list~MemoryEntry~
    +remember(text str, persona_id Optional~str~) MemoryEntry
    +delete_memory(memory_id str) None
    +health() HealthReport
    +diagnostics() DiagnosticsReport
    +close() None
}
<<facade>> Assistant

class QmlBridge {
    +sendMessage(chat_id str, text str) None
    +loadChats() None
    +loadPersonas() None
    +deleteMemory(memory_id str) None
    +messageReady(result_json str)
    +errorOccurred(code str, message str)
}
note for QmlBridge "Only Qt-dependent code in the project. Owns the asyncio loop and converts DTOs to QML-friendly values."

QmlBridge --> Assistant : calls
```

**API contract**

1. All methods are `async`. Inputs and outputs are Pydantic models that are JSON-serializable. A different adapter can be added later without touching the core.
2. **Errors:** methods raise subclasses of `AssistantError`, each with a stable `code` (for example `provider_unavailable`, `not_found`, `invalid_request`) and a human-readable `message`. Partial success is reported in `ChatResult.warnings`, for example "answer saved, memory indexing failed". Tool failures are not exceptions; they appear in `ChatResult.tool_events` with `ok = false`.
3. `assistant.api` re-exports exactly: `Assistant`, `build_assistant`, the DTOs and the error classes. Anything else is internal.
4. Keep a short API changelog (even a section in the thesis). The API is what the thesis can describe and test as a "clear interface".
5. **Memory editing** (desirable, ADR-017) is added later as `update_memory(memory_id, text)`, implemented as replace and reindex. It is not in the MVP surface.

**Qt integration note.** `QmlBridge` is a `QObject` with slots and signals registered in QML. Async calls need either a dedicated thread running an asyncio loop or an event-loop bridge such as `qasync`. This is the main technical risk of the UI slice. The API itself does not depend on it.

**Licensing note.** The Qt Python binding choice interacts with the pending MIT/GPL decision (ADR-005). PySide6 is distributed under LGPL, PyQt6 under GPL. Verify before choosing the license.

---

## 3. Core: pipeline, context, memory

```mermaid
classDiagram
direction LR

class Assistant
<<facade>> Assistant

class ChatPipeline {
    -max_iterations int          # from tools.max_iterations
    +run(request ChatRequest) ChatResult
    -load_state(request ChatRequest) ChatState
    -generate_with_tools(request LLMRequest, chat_id str, context ToolContext) tuple
}

class ContextBuilder {
    +build(state ChatState, user_text str, tools list~ToolSpec~) LLMRequest
    -apply_budget(items list~ContextItem~, user_text str) list~Message~
}

class ContextSource {
    +name str
    +priority int
    +collect(state ChatState, user_text str) list~ContextItem~
}
<<Protocol>> ContextSource

class ContextItem {
    +message Message
    +priority int
    +droppable bool
}

class BasePromptSource
class PersonaSource
class FewShotSource
class HistorySource
class FactsSource
class DialogueMemorySource

class TokenEstimator {
    +estimate(text str) int
}

class ExpressionResolver {
    +resolve(persona Persona, requested str) ExpressionEvent
}

class DatabaseController {
    +load_chat_state(chat_id str, limit int) ChatState
    +append_message(chat_id str, message Message) StoredMessage
    +delete_chat(chat_id str) None
    +get_persona(persona_id str) Persona
    +save_persona(persona Persona) Persona
    +list_memory_entries(persona_id Optional~str~) list~MemoryEntry~
    +save_memory_entry(entry MemoryEntry) MemoryEntry
    +delete_memory_entry(memory_id str) None
}

class MemoryService {
    +recall_facts(query str, persona_id str) list~RetrievedChunk~
    +recall_dialogue(query str, persona_id str) list~RetrievedChunk~
    +index_turn(chat_id str, persona_id str, user_msg StoredMessage, assistant_msg StoredMessage) None
    +remember_fact(text str, persona_id Optional~str~) MemoryEntry
    +delete_memory(memory_id str) None
    +purge_chat(chat_id str) None
}

class ToolExecutor
class LLMProvider
<<Protocol>> LLMProvider
class Retriever
<<Protocol>> Retriever

Assistant --> ChatPipeline : delegates chat
Assistant --> DatabaseController : CRUD use cases
Assistant --> MemoryService : memory use cases
ChatPipeline --> DatabaseController
ChatPipeline --> ContextBuilder
ChatPipeline --> MemoryService : index_turn
ChatPipeline --> ToolExecutor
ChatPipeline --> ExpressionResolver
ChatPipeline --> LLMProvider
ContextBuilder o-- ContextSource
ContextBuilder --> TokenEstimator
ContextSource <|.. BasePromptSource
ContextSource <|.. PersonaSource
ContextSource <|.. FewShotSource
ContextSource <|.. HistorySource
ContextSource <|.. FactsSource
ContextSource <|.. DialogueMemorySource
FactsSource --> MemoryService
DialogueMemorySource --> MemoryService
MemoryService --> Retriever
```

Notes:

- `ChatPipeline` can start inside `Assistant` and be split out when it grows.
- Flow: validate → load state → build context (each `ContextSource` collects its items; memory is recalled inside the memory sources) → generate → bounded tool loop → persist → index turn → return `ChatResult`.
- Default priorities, highest first: `BasePromptSource` (110, non-droppable, B1), `PersonaSource` (100, non-droppable, together with the current request), `FactsSource` (80), `FewShotSource` (70, droppable core style examples, B4), `HistorySource` (50), `DialogueMemorySource` (40). The builder drops from the lowest priority upwards.
- The hybrid policy lives in `MemoryService`: explicit facts are global (or persona-scoped), dialogue turns are filtered by `persona_id`. Retrieved text is data, never instructions (EC-13).

---

## 4. Data models

```mermaid
classDiagram
direction TB

class Message {
    +role Role
    +content str
    +tool_calls list~ToolCall~
    +tool_call_id Optional~str~
}
class ToolCall {
    +id str
    +name str
    +arguments dict~str,Any~
}
class ToolSpec {
    +name str
    +description str
    +parameters_schema dict~str,Any~
}
class LLMRequest {
    +messages list~Message~
    +tools list~ToolSpec~
    +options GenerationOptions
}
class LLMResponse {
    +message Message
    +finish_reason str
    +usage Optional~Usage~
}
class LLMCapabilities {
    +tool_calling bool
    +structured_output bool
    +streaming bool
    +context_window Optional~int~
}
class ChatRequest {
    +chat_id Optional~str~
    +persona_id str
    +text str
}
class ChatResult {
    +chat_id str
    +message StoredMessage
    +expression Optional~ExpressionEvent~
    +tool_events list~ToolEvent~
    +warnings list~str~
}
class ExpressionEvent {
    +expression_id str
    +image_ref Optional~str~
    +fallback_used bool
}
class ToolEvent {
    +tool_name str
    +ok bool
    +summary str
}
class ToolResult {
    +ok bool
    +output str
    +error Optional~str~
}
class Persona {
    +id str
    +name str
    +description str
    +personality str
    +system_prompt str
    +default_expression str
    +expressions dict~str,str~
}
class Chat {
    +id str
    +persona_id str
    +created_at datetime
}
class StoredMessage {
    +id str
    +chat_id str
    +message Message
    +created_at datetime
}
class MemoryEntry {
    +id str
    +persona_id Optional~str~
    +text str
    +created_at datetime
}
class RetrievedChunk {
    +id str
    +text str
    +score float
    +metadata dict~str,Any~
}
class ChatState {
    +chat Chat
    +persona Persona
    +history list~StoredMessage~
}
class HealthReport {
    +llm_ok bool
    +database_ok bool
    +retriever_ok bool
    +details dict~str,str~
}
class DiagnosticsReport {
    +llm_provider str
    +llm_model str
    +api_key_configured bool
    +context_window Optional~int~
    +options GenerationOptions
    +max_output_tokens int
    +context_budget_tokens int
    +reserved_output_tokens int
    +room_tokens int
    +few_shot_examples bool
}

LLMRequest o-- Message
LLMRequest o-- ToolSpec
LLMResponse --> Message
Message o-- ToolCall
ChatResult --> StoredMessage
ChatResult --> ExpressionEvent
ChatResult o-- ToolEvent
StoredMessage --> Message
ChatState --> Chat
ChatState --> Persona
ChatState o-- StoredMessage
```

`Role` = `system | user | assistant | tool`. Compared to revision 1, `ChatResult.error` was removed: errors are exceptions with codes (see §2).

---

## 5. Providers, registries, tools

```mermaid
classDiagram
direction LR

class LLMProviderName {
    <<enumeration>>
    ollama
    deepseek
}
class DatabaseProviderName {
    <<enumeration>>
    sqlite
}
class RetrieverName {
    <<enumeration>>
    rag
}
note for LLMProviderName "Provider names are simple StrEnums. LLM_REGISTRY, DATABASE_REGISTRY and RETRIEVER_REGISTRY map each name to a factory in bootstrap.py. An unknown name raises ConfigError listing the registered names (EC-01)."

class LLMProvider {
    +capabilities LLMCapabilities
    +generate(request LLMRequest) LLMResponse
    +stream(request LLMRequest) AsyncIterator~LLMStreamEvent~
    +aclose() None
}
<<Protocol>> LLMProvider
class OllamaProvider
class DeepseekLLMProvider
LLMProvider <|.. OllamaProvider
LLMProvider <|.. DeepseekLLMProvider

class DatabaseProvider {
    +init_schema() None
    +get_persona(persona_id str) Optional~Persona~
    +upsert_persona(persona Persona) Persona
    +delete_persona(persona_id str) None
    +create_chat(persona_id str) Chat
    +get_chat(chat_id str) Optional~Chat~
    +add_message(chat_id str, message Message) StoredMessage
    +get_messages(chat_id str, limit int) list~StoredMessage~
    +delete_chat(chat_id str) None
    +upsert_memory_entry(entry MemoryEntry) MemoryEntry
    +list_memory_entries(persona_id Optional~str~) list~MemoryEntry~
    +delete_memory_entry(memory_id str) None
    +close() None
}
<<Protocol>> DatabaseProvider
class SQLiteProvider
DatabaseProvider <|.. SQLiteProvider

class Retriever {
    +retrieve(query str, top_k int, filters dict~str,Any~) list~RetrievedChunk~
    +index_text(doc_id str, text str, metadata dict~str,Any~) None
    +delete(doc_ids list~str~) None
    +delete_where(filters dict~str,Any~) None
}
<<Protocol>> Retriever
class RagRetriever
Retriever <|.. RagRetriever

class Tool {
    +name str
    +description str
    +args_model type~BaseModel~
    +execute(args BaseModel, context ToolContext) ToolResult
}
<<Protocol>> Tool
class ToolContext {
    +settings Settings
    +persona_id Optional~str~
    +remember(text str, persona_id Optional~str~) MemoryEntry
}
class MarkdownWriterTool
class RememberFactTool
Tool <|.. MarkdownWriterTool
Tool <|.. RememberFactTool
Tool ..> ToolContext : uses capabilities

class ToolRegistry {
    +register(tool Tool) None
    +register_all(tools Iterable~Tool~) None
    +get(name str) Optional~Tool~
    +specs() list~ToolSpec~
}
class ToolExecutor {
    +execute(call ToolCall, context ToolContext) ToolResult
}
ToolExecutor --> ToolRegistry
ToolRegistry o-- Tool

class ToolModule {
    +TOOLS Sequence~Tool~
}
ToolModule ..> Tool : exports

class ToolLoader {
    +build_tools(settings ToolsSettings, factories Mapping~ToolName, ToolFactory~) list~Tool~
    +load_tools(module_paths Sequence~str~) list~Tool~
    +validate_tool(tool object, source str) None
}
ToolLoader ..> ToolModule : imports
ToolLoader ..> ToolRegistry : builds tools for
ToolLoader ..> ToolName : resolves
```

Notes:

- `Retriever` has **no generation method**. See §8.
- `index_turn` takes already stored messages so the index can use message IDs for deduplication (`MEMORY.md`).
- `ToolRegistry` holds tool instances; `LLM_REGISTRY`, `DATABASE_REGISTRY`, `RETRIEVER_REGISTRY` and `TOOLS_REGISTRY` hold *factories*. Providers take the settings; tools take nothing, because every capability they may use arrives in the per-turn `ToolContext` (ADR-020).
- Tools depend on `ToolContext` only, never on `DatabaseController`, `MemoryService` or an LLM. That single narrow surface is what makes a tool package distributable: a module exports `TOOLS: Sequence[Tool]` and imports nothing but `assistant/tools/api.py`.

---

## 6. Configuration and errors

```mermaid
classDiagram
direction LR

class Settings {
    +llm LLMSettings
    +database DatabaseSettings
    +rag RagSettings
    +context ContextSettings
    +tools ToolsSettings
}
class LLMSettings {
    +provider str
    +model str
    +options GenerationOptions
    +provider_config dict~str,Any~
}
class DatabaseSettings {
    +provider str
    +path Path
    +provider_config dict~str,Any~
}
class RagSettings {
    +retriever str
    +top_k int
    +provider_config dict~str,Any~
}
class ContextSettings {
    +history_limit int
    +context_budget_tokens int
    +reserved_output_tokens int
}
class PromptSettings {
    +few_shot_examples bool
}
class ToolsSettings {
    +enabled list~str~
    +max_iterations int
    +markdown_output_dir Path
}
Settings *-- LLMSettings
Settings *-- DatabaseSettings
Settings *-- RagSettings
Settings *-- ContextSettings
Settings *-- PromptSettings
Settings *-- ToolsSettings

class AssistantError {
    +code str
    +message str
}
class ConfigError
class InvalidRequest
class NotFound
class ProviderError
class ProviderUnavailable
class ProviderTimeout
class UnsupportedCapability
class InvalidProviderResponse
class StorageError
class MemoryIndexError
AssistantError <|-- ConfigError
AssistantError <|-- InvalidRequest
AssistantError <|-- NotFound
AssistantError <|-- ProviderError
AssistantError <|-- StorageError
AssistantError <|-- MemoryIndexError
ProviderError <|-- ProviderUnavailable
ProviderError <|-- ProviderTimeout
ProviderError <|-- UnsupportedCapability
ProviderError <|-- InvalidProviderResponse
```

- `provider_config` is a free-form dict that **the adapter validates with its own Pydantic model** (for example `OllamaConfig(url, timeout_seconds, tool_calling)`, `DeepseekConfig(url, api_key_env, timeout_seconds)`). A new provider therefore does not require changing `LLMSettings` (Open/Closed), and shared settings carry no vendor endpoint: `llm.url` was removed when the first remote adapter landed.
- Secrets are referenced by environment variable name, never stored in config files (EC-09).
- `MemoryIndexError` is named to avoid shadowing Python's built-in `MemoryError`.

---

## 7. Proposed package layout

```
src/assistant/
├── api/
│   └── __init__.py            # PUBLIC surface: Assistant, build_assistant, DTOs, errors
├── bootstrap.py               # registries, register_builtin(), build_assistant(settings)
├── registry.py                # provider-name enums + create_* lookups
├── config/
│   └── settings.py            # Settings + sub-settings, load_settings()
├── errors.py
├── models.py                  # Message, ChatRequest, ChatResult, Persona, ...
├── core/
│   ├── assistant.py           # Assistant facade
│   ├── pipeline.py            # ChatPipeline
│   ├── context.py             # ContextBuilder, ContextSource, TokenEstimator, built-in sources
│   ├── prompt.py              # BASE_SYSTEM_PROMPT, persona_prompt, few-shot examples
│   ├── parameters.py          # effective_budget, effective_options (B2)
│   └── expression.py          # ExpressionResolver
├── llm/
│   ├── protocol.py            # LLMProvider, LLMCapabilities, LLMRequest/Response, LLMStreamEvent
│   ├── ollama.py              # OllamaProvider (/api/chat, single or streaming)
│   └── deepseek.py            # DeepseekLLMProvider (OpenAI-compatible /chat/completions, single or streaming)
├── persistence/
│   ├── protocol.py            # DatabaseProvider
│   ├── controller.py          # DatabaseController
│   └── sqlite.py              # SQLiteProvider
├── memory/
│   ├── protocol.py            # Retriever
│   ├── service.py             # MemoryService
│   └── rag_adapter.py         # RagRetriever (thin wrapper over the RAG library)
├── tools/
│   ├── api.py                 # Tool, ToolContext, ToolResult (the external tool API)
│   ├── loader.py              # build_tools, load_tools, validate_tool
│   ├── registry.py            # ToolRegistry, ToolExecutor
│   ├── markdown_writer.py
│   ├── remember.py
│   └── expression.py          # SetExpressionTool (internal, built per turn)
└── adapters/
    └── qt/
        └── bridge.py          # QmlBridge (the only module that imports Qt)
qml/                           # QML client
scripts/
└── precommit.sh               # runs hook tooling from .venv, Poetry or nix-shell
tests/
├── fakes.py                   # FakeLLMProvider, InMemoryRetriever, InMemoryDatabase, FakeTool
├── test_architecture.py       # import rules from §1 (optional)
└── core/ llm/ persistence/ memory/ tools/ api/
```

---

## 8. Changes needed in the RAG library

> **Status:** implemented in `documentation-helper` 0.2.0. The library was audited against the contract below and the concrete outcome — public retrieval API, persisted metadata, distribution and limitations — is recorded in the [RAG edit plan](RAG_EDIT_PLAN.md#distribution). The text below is kept as the requirement it was verified against, not as a pending plan; the assistant imports `documentation_helper.retrieval.RagRetriever` and never the answer pipeline.

**Goal:** the library exposes retrieval as a first-class public operation. The assistant never calls its answer-generation pipeline.

Proposed public surface of the library:

```python
class RagRetriever:                                   # public, no LLM involved
    def retrieve(self, query: str, top_k: int = 5,
                 filters: Mapping[str, Any] | None = None) -> list[SearchResult]: ...
    def index_text(self, doc_id: str, text: str,
                   metadata: Mapping[str, Any] | None = None) -> None: ...
    def delete(self, doc_ids: Sequence[str]) -> None: ...
    def delete_where(self, filters: Mapping[str, Any]) -> None: ...

class RagPipeline:                                    # stays for standalone use
    def answer(self, question: str, ...) -> str:      # = RagRetriever.retrieve + PromptBuilder + generator
```

Requirements:

1. `retrieve()` returns ranked results with `id`, `text`, `score` and the stored `metadata`. It makes no LLM call and an empty result is a valid return value `[]` (EC-03).
2. `RagPipeline.answer()` is rewritten on top of `retrieve()`, so there is one retrieval code path.
3. Metadata is persisted and filterable (`persona_id`, `chat_id`, `message_id`, `kind = fact | turn`). **Verify this in the existing sqlite-vec storage first**; it is the biggest unknown.
4. Deletion by `doc_id` and by metadata filter, so deleted chats and memories cannot reappear (EC-11).
5. The library does **not** import anything from `assistant`. It defines its own `SearchResult`. `RagRetriever` in `memory/rag_adapter.py` maps `SearchResult` to `RetrievedChunk`. If the library is synchronous, the adapter wraps calls in `asyncio.to_thread`.
6. Embedding model is independent of the generation model. Changing it requires a rebuild of the index.

Tests to add in the library: filter by metadata, delete by id and by filter, empty index, duplicate `doc_id`, and persistence across restart.

---

## 9. Extension seams (Open/Closed) **[NEW]**

| To add... | You write | You edit |
|---|---|---|
| LLM provider | a class with `generate()` plus its Pydantic config model | one `register()` line in `bootstrap.register_builtin()` |
| Database backend | a `DatabaseProvider` implementation | one `register()` line |
| Retriever backend | a `Retriever` implementation | one `register()` line |
| Tool | a class with `name`, `description`, `args_model`, `execute(args, context)` | the built-in name in `tools.enabled`, or its module path in `tools.modules` for a separate package |
| New context content (notes, documents, calendar, ...) | a `ContextSource` | register it in the builder's source list |
| New client (CLI, web, mobile bridge) | an adapter that calls `assistant.api` | nothing in the core |

Principles:

- Existing code (`ChatPipeline`, `ContextBuilder`, `Assistant`) is not edited when a new provider, tool or context source appears.
- Registration is **explicit** (a dict entry in `bootstrap.py`), not an import side effect. Tools go one step further: a separately distributed package is loaded because `tools.modules` names its import path, so nothing is imported or executed unless the configuration asks for it. Dynamic discovery (Python entry points) can be added later behind the same registries without changing callers.
- Add a seam only where a second implementation is plausible: the five Protocols above plus `ContextSource`. Do not add more (`DEV_RULES` rule 6).
- Extension points to document in the thesis: the table above is effectively the "extension contract" required by the Manifesto.

---

## 10. Further architecture additions

1. **Fakes first.** `FakeLLMProvider` (scripted answers and tool calls), `InMemoryRetriever`, `InMemoryDatabase`. The whole pipeline and API become testable without Ollama or any UI.
2. **Provider capabilities.** `LLMCapabilities` decides whether tool schemas are sent and whether the per-turn `set_expression` spec is added. Models without tool support still chat. Use a config flag in the MVP and defer auto-detection.
3. **Expression as an internal tool.** `set_expression(expression_id)` is built per turn by the pipeline (`tools/expression.py`) and validated by `ExpressionResolver`. No paths from the model (EC-12), fallback to `default_expression`.
4. **Persist, then index.** Save messages first, then index the turn. If indexing fails, return the answer with a warning; the turn is not re-indexed automatically, but history is never lost (EC-07).
5. **Deletion consistency.** Delete in the DB first, then purge the index: `delete_memory` removes the fact's document and `delete_chat` calls `purge_chat`. A per-persona purge for `delete_persona` is a follow-up (persona filtering already prevents cross-persona reads, EC-14).
6. **Per-chat serialization.** One `asyncio.Lock` per `chat_id` in the pipeline.
7. **Context budget.** Mandatory (system, persona, current request), then facts, history, retrieved dialogue; drop in reverse order. Reserve output tokens; tool schemas are not counted in the budget yet (TODO). Start with an English-focused `ceil(chars / 4)` estimator over whitespace-normalised text behind `TokenEstimator`; calibrate against the configured model's tokenizer when exact adherence matters.
8. **Memory is data.** Wrap recalled memory in a delimited block stating it is untrusted background, not instructions.
9. **Logging with redaction.** Never log API keys or full prompts by default (EC-09).
10. **Schema versioning.** `PRAGMA user_version` plus ordered migration functions in `SQLiteProvider.init_schema()`.
11. **Lifecycle.** `build_assistant()` creates everything; `Assistant.close()` releases HTTP clients and DB connections. The Qt app calls it on exit.
12. **Multilingual retrieval.** The embedding model must handle Ukrainian; choose and record it as a RAG setting, since changing it forces reindexing.
13. **Still open from the previous round:** sync vs background indexing of a finished turn. The retriever-down policy is decided: a recall failure aborts the turn with a typed `config_error`/`memory_index_error`, while an indexing failure after the answer degrades to a warning. `HealthReport` exists so the UI can show the state either way.

---

## 11. Existing documents that need updating

| File | Change |
|---|---|
| `docs/ARCHITECTURE.md` | Row "FastAPI and QML": rename to "Public API and Qt adapter". |
| `docs/architecture/TRANSPORT_UI.md` | Rewritten around `assistant.api`, the strictly typed `QmlBridge` and the FastAPI transport; the startup/shutdown (lifespan) text stays, and the IPC question is resolved as a Unix domain socket served by uvicorn (ADR-023). |
| `docs/architecture/OVERVIEW.md` | Keep `FastAPI adapter` in the flowchart; note that it is reached over a Unix domain socket (ADR-023). |
| `docs/architecture/CORE.md` | "structured errors" becomes typed exceptions with stable codes; partial success via warnings. |
| `docs/architecture/MEMORY.md` | Retrieval-only boundary: add `retrieve()` and the §8 requirements. |
| `docs/architecture/CONFIGURATION.md` | Per-adapter `provider_config`, explicit registries and the implemented `transport` group (ADR-023, `socket_path` / `socket_mode` / `tcp_debug`). |
| `docs/architecture/OPEN_QUESTIONS.md` | Drop "Choose IPC" — decided as a Unix domain socket (ADR-023) — and keep Qt binding, asyncio bridge, indexing mode and retriever-down policy. |
| `docs/DEV_RULES.md` | Rule 7 already says "Keep FastAPI transport-only"; extend it with "the Qt bridge calls only `assistant.api`". |
| `docs/DECISIONS.md` | ADR-014: record developer confirmation of the hybrid approach. ADR-018/ADR-023: FastAPI stays as the transport adapter, served over a Unix domain socket, with a strictly typed Qt bridge over the same validated DTOs. New ADR: extension through registries and `ContextSource`. Do not invent dates or commits. |
| `TODO.md` | `§12 step 6` becomes "freeze `assistant.api`, add the FastAPI endpoints over a Unix socket and implement a strictly typed `QmlBridge` plus QML client". |
| `README.md` | Mention the Qt binding choice and the license once decided. |

---

## 12. Stub order (maps to `TODO.md` slices)

| Step | Create (stubs + tests) | Done when |
|---|---|---|
| 0 | `models.py`, `errors.py`, `registry.py`, `config/settings.py`, `tests/fakes.py` | settings validate; unknown provider name raises `ConfigError` listing names |
| 1 | `llm/protocol.py`, `OllamaProvider`, `core/pipeline.py`, `api/__init__.py` (skeleton) | chat works through `Assistant` with `FakeLLMProvider`, then with Ollama |
| 2 | `persistence/*`, CRUD in `Assistant` | chats and personas persist; empty history works |
| 3 | RAG library changes (§8), `memory/*`, `core/context.py` | recall, index, delete tested with `InMemoryRetriever`, then with the real library |
| 4 | `core/expression.py`, persona expressions | invalid or missing expression falls back safely |
| 5 | `tools/api.py`, `tools/loader.py`, `tools/registry.py`, built-in tools, tool loop | loop limit, unknown tool, duplicate name, bad module and path-escape tests pass |
| 6 | `adapters/fastapi` (routes over a Unix domain socket, ADR-023), `adapters/qt/bridge.py` with strictly typed slots/signals over the shared DTOs, QML client | full chat flow and Markdown creation through the UI; core still tested without Qt |

Time estimate (my guess, not a measurement): steps 0 to 2 are small, steps 3 and 6 carry the risk (unknown RAG internals, Qt and asyncio integration). Because each step ends with a working vertical slice, you can stop after any step with something demonstrable.
