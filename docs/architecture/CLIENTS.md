# Clients and the client contract

Accepted: a client is a **separate adapter** over one abstract contract. The
backend never knows which client is connected, and a client never imports core,
provider or transport modules. This document records the interface, the layering
and the reasons for the segregation (ADR-026).

## The interface

Every client exposes the same operations as the `Assistant` facade:

| Client operation | HTTP route | Tauri command | Python |
|---|---|---|---|
| `health()` | `GET /health` | `health` | `ClientAdapter.health` |
| `diagnostics()` | `GET /diagnostics` | `diagnostics` | `ClientAdapter.diagnostics` |
| `chat(ChatRequest)` / `send(...)` | `POST /chat` | `chat` | `ClientAdapter.chat` |
| `chat_stream(ChatRequest)` (B6) | `POST /chat/stream` (SSE) | `chat_stream` (Tauri `Channel`) | `ClientAdapter.chat_stream` |
| `createChat(personaId)` | `POST /chats` | `create_chat` | `ClientAdapter.create_chat` |
| `listChats()` | `GET /chats` | `list_chats` | `ClientAdapter.list_chats` |
| `getHistory(chatId, limit)` | `GET /chats/{id}/messages` | `get_history` | `ClientAdapter.get_history` |
| `deleteChat(id)` | `DELETE /chats/{id}` | `delete_chat` | `ClientAdapter.delete_chat` |
| `listPersonas()` / `getPersona(id)` | `GET /personas`, `GET /personas/{id}` | `list_personas`, `get_persona` | `ClientAdapter.list_personas`, `get_persona` |
| `savePersona(persona)` | `PUT /personas/{id}` | `save_persona` | `ClientAdapter.save_persona` |
| `deletePersona(id)` | `DELETE /personas/{id}` | `delete_persona` | `ClientAdapter.delete_persona` |
| `listMemories(personaId?)` | `GET /memories?persona_id=` | `list_memories` | `ClientAdapter.list_memories` |
| `remember(text, personaId?)` | `POST /memories` | `remember` | `ClientAdapter.remember` |
| `deleteMemory(id)` | `DELETE /memories/{id}` | `delete_memory` | `ClientAdapter.delete_memory` |

**The DTOs are the shared vocabulary**, not only the method names: `Persona`,
`Chat`, `StoredMessage`, `Message`, `ChatResult`, `MemoryEntry`, `HealthReport`,
`DiagnosticsReport`, `GenerationOptions`, `ErrorResponse` and, for streamed
turns, `ChatStreamEvent` with `StreamEventType` (`delta`/`tool`/`done`/`error`).
The Pydantic models in `src/assistant/models.py` are the
source of truth; `src/assistant/api/__init__.py` re-exports them, the TypeScript
interface in `assistant-tauri/src/client.ts` mirrors them field for field, and
the Rust commands pass the same JSON through without renaming. A view imports
the contract and the DTO types only.

**Streaming (B6).** `chat_stream` is an additive operation on the same contract:
the Python `ClientAdapter.chat_stream` reads the SSE frames of
`POST /chat/stream`, and the Tauri `sendStream(id, personaId, text, onEvent)`
does the same across the socket — the `chat_stream` command decodes the chunked
body as it arrives in Rust and pushes every frame over a Tauri `Channel`, so
the view renders deltas while the model is generating. Pre-flight failures
raise (or reject) before the first event; an `error` frame becomes the typed
exception instead of an event. `chat()` / `send()` stay the non-streaming call,
the backend never branches on the client, and `POST /chat` keeps working for a
provider whose declared `streaming` capability is false.

**The wire interface** is FastAPI over the local Unix domain socket (ADR-023):
JSON request/response bodies, the shared `{code, message}` error envelope, and
no authentication because the socket is private (`0600`). The route table and
status mapping are in [TRANSPORT_UI.md](TRANSPORT_UI.md); the Tauri-specific
command table is in [assistant-tauri/CONTRACT.md](../../assistant-tauri/CONTRACT.md).

## Layering (the segregation rule)

```text
UI view (QML / TypeScript / script)
        │  depends on the contract only
        ▼
AssistantClient  ──  interface + DTOs (no transport code)
        │
        ├── Tauri:  TS client → invoke() → Rust commands → HTTP/1.1 over UDS
        ├── Qt:     ClientAdapter (httpx over UDS) → QmlBridge → QML
        ├── Python: ClientAdapter (httpx over UDS) → scripts
        └── Mock:   MockClient (in memory, browser preview)
        ▼
FastAPI routes (thin) → Assistant facade → core / providers
```

Rules that keep the separation real:

1. A client imports `assistant.api` DTO types and its own transport library —
   never `assistant.core`, `assistant.llm`, `assistant.persistence` or a concrete
   provider.
2. The backend and the facade know nothing about a UI runtime; there is no
   "desktop mode" branch in the core.
3. No client imports another client. The Qt bridge and the Tauri client share
   the contract and the DTO field names, not code or a runtime.
4. Transport details (socket path, HTTP verbs, `invoke` command names) stay in
   the client's adapter layer. A view never opens a socket and never builds a
   URL.
5. Error codes are stable and shared; a client maps the envelope back to a
   typed error and displays `code` + `message`.

## Why this approach

- **Provider and UI independence (Manifesto).** "Core logic depends on typed
  contracts rather than concrete integrations. Components should be replaceable
  and testable independently where justified." A UI runtime is an integration
  like any other: the contract keeps the core independent of Qt, Tauri, HTTP and
  the socket path.
- **Testability.** The same core is exercised three ways: directly with fake
  providers (`tests/`), through a real server on a temporary socket
  (`tests/test_fastapi_transport.py`, `tests/test_client_adapter.py`), and
  through the UI against a mock client (`MockClient`). A view can be developed
  before the backend route exists, and a route can be tested without a window.
- **Multiple clients.** The Qt/QML client, the Tauri client, scripts and future
  clients (CLI, another desktop toolkit, an editor plugin) realise the same
  operations. Orchestration, persistence and provider selection are written
  once in the facade; clients only translate user actions and render DTOs.
- **Replaceable transport.** Moving from a Unix socket to loopback TCP for
  debugging (or to another local IPC later) is an adapter change; the client
  contract and the views do not change.
- **Local-first security.** The only endpoint is the private UDS; there is no
  public port, no CORS surface and no token to leak. Browser `fetch` cannot open
  a UDS, which is why the Tauri client keeps HTTP in Rust — still behind the
  same contract.

## Error contract

Every failure crosses the boundary as `{code, message}` (see
`src/assistant/adapters/fastapi/http_errors.py`). A client must:

- map known codes back to its typed error (`BackendError` in TypeScript,
  `AssistantError` in Python);
- surface the code and message to the view, without parsing prose;
- treat a connection failure as `transport_error`;
- treat `internal_error` as a server bug: show the message and the request id;
  the matching traceback is in the backend log at `ERROR` (`assistant.server`).

## Adding a client

1. Implement the operations above against the transport (or in memory for a
   preview).
2. Reuse the DTO field names; do not invent a second shape.
3. Map the `{code, message}` envelope to a typed error.
4. Resolve the socket the way the server does, or accept it from configuration;
   never hardcode `$XDG_RUNTIME_DIR`.
5. Keep views dependent on the contract interface only, and add a contract test
   that drives a real server on a temporary socket.

## Current realisations

| Client | Contract | Transport | Notes |
|---|---|---|---|
| Tauri sidebar | `assistant-tauri/src/client.ts` | TypeScript → Rust commands → HTTP/1.1 over UDS | Native window; browser preview uses `MockClient` |
| Qt/QML client (planned) | Python `AssistantClient` protocol | `ClientAdapter` (httpx over UDS) | `QmlBridge` is still a placeholder; it will use `ClientAdapter` and the typed DTOs (ADR-023) |
| Scripts / Python | Python `AssistantClient` protocol | `ClientAdapter` | Used by tests and automation |
| Browser preview | TypeScript `AssistantClient` | `MockClient` | No backend needed; in-memory DTOs |
