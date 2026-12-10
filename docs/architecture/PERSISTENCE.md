# Persistence

Accepted: SQLite is the default and only MVP database implementation, behind Database Provider, Database Factory and Database Controller. The controller exposes application-level persistence operations; the factory creates the selected provider; the provider owns SQLite-specific operations. Core must not issue SQLite-specific SQL.

Proposed logical entities (not a schema): Persona, Chat, Message, explicit Memory Entry and retrieval index metadata. Personas and expression mappings are stored in the database. Chats reference personas; messages reference chats. Use stable IDs and timestamps. Images may be stored as local files referenced by DB records; actual storage strategy is open.

RAG vector storage can use the existing sqlite-vec implementation. One logical memory index is sufficient; whether it shares the application DB file is unresolved. Do not couple the RAG library to the application's relational schema prematurely.

Preserve original history independently of derived embeddings. Deleting a chat or memory must remove or invalidate associated index records so deleted data cannot reappear in retrieval. Editing explicit memory requires reindexing. Handle failed writes, missing assets, schema changes and embedding model changes without silently destroying data.

MVP UI target: view and delete memories; editing is desirable and may be implemented as replace/reindex. Exact schema, migrations and concurrency strategy remain open.
