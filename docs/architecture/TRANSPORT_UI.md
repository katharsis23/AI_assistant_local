# Transport and UI

Accepted: FastAPI is a thin transport adapter, not the application core. Qt/QML is the reference desktop client. Non-streaming responses are sufficient for MVP; streaming is deferred polish.

FastAPI startup initializes settings and application components once, and shutdown releases resources. Routes validate/translate transport DTOs and call the facade or relevant application controllers. Do not place orchestration, retrieval or provider selection in routes. The core remains callable from Python and tests.

**FastAPI stays** (ADR-018 and ADR-023): removing it is not planned for this repository. What changes is how the process is reachable — uvicorn is intended to serve the ASGI app on a **Unix domain socket by default**, because a single local client needs no TCP port and nothing should be exposed to the network. Loopback TCP remains only as an explicit fallback for debugging. That makes socket lifecycle part of startup/shutdown (path from configuration, restrictive permissions, stale-socket cleanup, removal on exit) and must report permission problems cleanly (EC-10).

The Qt client talks to the transport through a **strictly typed bridge**: request and response payloads are the validated Pydantic DTOs shared with the HTTP layer, never ad-hoc dicts. A contract change then fails type checking and tests instead of drifting silently between the QML side and the backend. The detailed client design — `AssistantClient` → `QmlBridge` → `AppWindow` layers, the slot/signal contract, QML views, message actions and client-side theming — is specified in [QT_CLIENT.md](QT_CLIENT.md).

MVP UI: chat and history, persona creation/selection and expression image display, basic memory inspection/deletion, visible tool results/errors. Memory editing is desirable. Advanced configuration can remain file-based; ordinary users should be able to use configured defaults without writing plugins. IPC is decided (Unix domain socket, ADR-023); the endpoint schema and QML integration details remain open.

Verify a complete chat flow and Markdown creation through UI/API, and verify the same core behavior without FastAPI.

## Implemented HTTP surface (ADR-023, ADR-024)

`src/assistant/adapters/fastapi/` — `app.py` (factory and lifespan), `routes.py` (endpoints), `http_errors.py` (error mapping), `server.py` (socket lifecycle), `__main__.py` (runner). Every route validates a DTO from `assistant.api` and calls exactly one facade method; startup builds the facade through `build_assistant`, which migrates the store and seeds the default persona (ADR-024).

| Method and path | Facade call | Notes |
|---|---|---|
| `GET /` | — | Discovery document (name, version, `/docs`, `/health`); hidden from the schema. |
| `GET /health` | `health()` | Always `200`; degradation is data in `llm_ok`/`database_ok`/`retriever_ok` plus `details`. |
| `POST /chat` | `chat(ChatRequest)` | `{persona_id, chat_id?, text}` in, `ChatResult` out (`chat_id`, stored message, expression, tool events, warnings). |
| `POST /chats` | `create_chat(CreateChatRequest)` | `201` with the new chat. |
| `GET /chats` | `list_chats()` | Newest first, as the provider returns them. |
| `DELETE /chats/{id}` | `delete_chat(id)` | `204`; an unknown id is not an error (deletion is idempotent). Deletes the history and purges the chat's turn embeddings from the index (ADR-025). |
| `GET /chats/{id}/messages` | `get_history(id, limit)` | `limit` is a query parameter; an unknown chat returns an empty list. |
| `GET /personas`, `GET /personas/{id}` | `list_personas()`, `get_persona(id)` | An unknown id is a `404`. |
| `PUT /personas/{id}` | `save_persona(Persona)` | The body must repeat the path id (`400` otherwise) so a typo cannot create a second persona. |
| `DELETE /personas/{id}` | `delete_persona(id)` | Cascades to chats and memories (EC-11); the persona's indexed documents are not purged yet (TODO, leak-safe through the persona filter). |
| `GET /memories?persona_id=`, `POST /memories`, `DELETE /memories/{id}` | `list_memories()`, `remember(RememberRequest)`, `delete_memory(id)` | `POST` returns `201`; `persona_id` on the request is optional (a fact shared by every persona). |

**Error envelope.** All errors share `ErrorResponse` (`code`, `message`), and `http_errors.py` is the only place that maps codes to statuses: `invalid_request` → `400`, `not_found` → `404`, `unsupported_capability` → `501`, `provider_unavailable` → `503`, `provider_timeout` → `504`, `invalid_provider_response`/`provider_error` → `502`, and everything else (`storage_error`, `config_error`, `transport_error`, an unmapped code) → `500`. FastAPI's own body validation is translated to the same envelope with `code = "invalid_request"` and status `422` — the status differs from the `400` map on purpose so a client can tell a malformed payload from a rejected request. Errors never include provider payloads or secrets (EC-02, EC-09).

**Running it.** `python -m assistant.adapters.fastapi` serves the socket described in `CONFIGURATION.md` (default `$XDG_RUNTIME_DIR/assistant/api.sock`, mode `0600`). The runner raises the `assistant.*` logger to `INFO` and logs the endpoint it bound (`Serving the assistant API on the Unix socket … (mode 0600)`), so the socket path can be copied from the process output; a step-by-step `curl --unix-socket` walkthrough lives in [README.md](../../README.md#running-the-api). `uvicorn assistant.adapters.fastapi.app:create_app --factory` still works but is debugging-only: uvicorn then binds the endpoint itself, so the permission and cleanup guarantees are lost. SIGINT/SIGTERM request a graceful shutdown so the socket file is removed; after a `SIGKILL` the leftover file is detected as stale on the next start and replaced, while a *live* listener or a non-socket file on that path is refused with `TransportError` rather than deleted.

**Testing.** `tests/test_fastapi_transport.py` starts the real server on a temporary socket in a background thread and talks to it with `httpx.HTTPTransport(uds=...)`, so the contract is exercised end to end with fake providers; `tests/test_transport_socket.py` covers the filesystem lifecycle; core behaviour stays testable without FastAPI.
