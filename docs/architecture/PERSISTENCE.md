# Persistence

Accepted: SQLite is the default and only MVP database implementation, behind Database Provider, Database Factory and Database Controller. The controller exposes application-level persistence operations; the factory creates the selected provider; the provider owns SQLite-specific operations. Core must not issue SQLite-specific SQL.

Proposed logical entities (not a schema): Persona, Chat, Message, explicit Memory Entry and retrieval index metadata. Personas and expression mappings are stored in the database. Chats reference personas; messages reference chats. Use stable IDs and timestamps. Images may be stored as local files referenced by DB records; actual storage strategy is open.

RAG vector storage can use the existing sqlite-vec implementation. One logical memory index is sufficient; whether it shares the application DB file is unresolved. Do not couple the RAG library to the application's relational schema prematurely.

Preserve original history independently of derived embeddings. Deleting a chat or memory must remove or invalidate associated index records so deleted data cannot reappear in retrieval. Editing explicit memory requires reindexing. Handle failed writes, missing assets, schema changes and embedding model changes without silently destroying data.

MVP UI target: view and delete memories; editing is desirable and may be implemented as replace/reindex.

## Implemented MVP schema (ADR-021)

`src/assistant/persistence/sqlite.py` is the only module that knows SQL. Four tables, all keyed by stable text ids:

| Table | Columns | Notes |
|---|---|---|
| `personas` | `id`, `name`, `description`, `personality`, `system_prompt`, `default_expression`, `expressions` | `expressions` is a JSON object of `name -> image reference` |
| `chats` | `id`, `persona_id`, `created_at` | `persona_id` references `personas` with `ON DELETE CASCADE` |
| `messages` | `id`, `chat_id`, `seq`, `role`, `content`, `tool_calls`, `tool_call_id`, `created_at` | `UNIQUE (chat_id, seq)`; `tool_calls` is a JSON array, `tool_call_id` links a `Role.tool` reply to its call |
| `memory_entries` | `id`, `persona_id`, `text`, `created_at` | `persona_id` is nullable (a fact shared by every persona) and cascades on delete |

Guarantees the provider keeps:

- **Ordering.** `add_message` computes `seq = MAX(seq) + 1` per chat inside a single statement, so history is chronological without trusting wall-clock timestamps; `get_messages(limit)` selects the newest `limit` rows and returns them oldest first.
- **Concurrency.** `sqlite3` is synchronous, so every operation runs in a worker thread via `asyncio.to_thread` and all access is serialised by one `asyncio.Lock` over a lazily opened connection (`check_same_thread=False`, autocommit, `PRAGMA foreign_keys = ON`, WAL for file databases). No new dependency such as `aiosqlite` was added.
- **Versioning.** `PRAGMA user_version` stores the schema version; a database written by a newer build is refused with `StorageError` instead of being modified (EC-07), and migrations are applied in order on open.
- **Startup migration and seeding (ADR-024).** `DatabaseController.init_schema()` makes "the store exists and matches this build" an explicit startup step, and `Assistant.start()` runs it before the facade is published, so a refused schema fails the process instead of degrading `health()`. Startup then seeds the default persona (`core.personas.default_persona()`), insert-only: `ensure_persona()` reads first and writes only when the row is absent, so a restarted process never overwrites a persona the user edited and brings back one the user deleted.
- **Deletion.** Deleting a persona cascades to its chats, their messages and its memory entries, so deleted records cannot reappear (EC-11).
- **Corruption.** A malformed JSON column, an unknown role or an unparsable timestamp raises `StorageError`; no driver exception (`sqlite3.Error`) escapes the persistence boundary.
- **Timestamps** are stored as UTC ISO 8601 so lexical order equals chronological order, and are returned with `tzinfo` set.

## Vector index (separate database)

The RAG index does **not** share the assistant database file. `RagRetriever` builds the library store from `rag.provider_config` (`db_path`, default `data/rag_store.db`, plus `uploads_dir` and the embedding provider/model), so the relational schema and the `vec0` virtual table keep independent lifetimes, migrations and rebuilds (ADR-025). No assistant module issues SQL against the library's tables; `memory/rag_adapter.py` is the only boundary.

Indexing rules:

- Every explicit fact and every completed turn is one document keyed by `doc_id` (`fact-<hex>`, `turn:<user_message_id>:<assistant_message_id>`); `index_text` replaces an existing document, so re-indexing an edited text cannot leave a stale chunk behind (EC-11).
- A fact is embedded and indexed **before** its `memory_entries` row is written, so a failed embed leaves nothing stored and `POST /memories` answers `memory_index_error` (README). A turn is different: the history is persisted first, so a failed index becomes a `warnings` entry on an otherwise successful turn.
- `DELETE /memories/{id}` removes the database row and then the indexed document. `MemoryService.purge_chat()` (`delete_where({"chat_id": ...})`) does the same for a whole chat; it is implemented and tested but `Assistant.delete_chat` does not call it yet, so turn embeddings of a deleted chat stay in the index until that wiring is added.
- `memory_entries` remains the source of truth for explicit facts: `GET /memories` reads the assistant database, not the index, so a lost or rebuilt index never hides a stored fact.
- Losing the index file degrades recall only; it never touches user history, and the turn still succeeds with a warning (EC-03, EC-11).
