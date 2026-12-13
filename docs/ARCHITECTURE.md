# Architecture index

Status: architectural direction agreed; implementation details remain incremental. Read only the relevant documents. Accepted decisions override proposals; see [decision log](DECISIONS.md).

| Topic | Document |
|---|---|
| Product boundaries and MVP | [Overview](architecture/OVERVIEW.md) |
| Settings, factories | [Configuration](architecture/CONFIGURATION.md) |
| Facade and runtime flow | [Core](architecture/CORE.md) |
| Protocols and adapters | [Providers](architecture/PROVIDERS.md) |
| SQLite and controllers | [Persistence](architecture/PERSISTENCE.md) |
| RAG and context | [Memory](architecture/MEMORY.md), [RAG edit plan](architecture/RAG_EDIT_PLAN.md) |
| Personality and expression triggers | [Personas](architecture/PERSONAS.md) |
| Tool calling and trust | [Tools](architecture/TOOLS.md) |
| Notes generation | [Tools](architecture/TOOLS.md), [Notes edit plan](architecture/NOTES_EDIT_PLAN.md) |
| FastAPI and QML | [Transport and UI](architecture/TRANSPORT_UI.md) |
| Client contract, multiple clients | [Clients](architecture/CLIENTS.md) |
| Unresolved choices | [Open questions](architecture/OPEN_QUESTIONS.md) |

Do not load all documents by default. Exact class signatures, package layout and schemas are intentionally deferred.
