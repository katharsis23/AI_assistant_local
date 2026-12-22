# Frontend contract

The TypeScript frontend depends only on the abstract `AssistantClient`
(`src/client.ts`); realisations are swappable and views never import backend
code (ADR-026).

| Layer | File | Responsibility |
|---|---|---|
| Contract | `src/client.ts` | `AssistantClient` interface, DTOs mirroring `src/assistant/models.py`, `BackendError` |
| Factory | `src/clientFactory.ts` | `createClient()` picks `TauriClient` inside Tauri, `MockClient` in a plain browser |
| Native | `src/tauriClient.ts` | Implements the contract with `invoke()` commands and maps `{code, message}` to `BackendError` |
| Mock | `src/mockClient.ts` | In-memory preview with the same DTOs |
| Rust | `src-tauri/src/commands.rs`, `http_uds.rs` | Thin commands plus HTTP/1.1 over the Unix socket (buffered responses and the incremental chunked/SSE reader behind `chat_stream`) |

## Methods → HTTP → Tauri command

| AssistantClient | HTTP | Tauri command |
|---|---|---|
| `health()` | `GET /health` | `health` |
| `diagnostics()` | `GET /diagnostics` | `diagnostics` |
| `listChats()` | `GET /chats` | `list_chats` |
| `createChat(personaId)` | `POST /chats` | `create_chat` |
| `deleteChat(id)` | `DELETE /chats/{id}` | `delete_chat` |
| `history(id, limit=50)` | `GET /chats/{id}/messages?limit=` | `get_history` |
| `send(id, personaId, text)` | `POST /chat` | `chat` |
| `sendStream(id, personaId, text, onEvent)` | `POST /chat/stream` (SSE) | `chat_stream` |
| `listPersonas()` | `GET /personas` | `list_personas` |
| `getPersona(id)` | `GET /personas/{id}` | `get_persona` |
| `savePersona(p)` | `PUT /personas/{id}` | `save_persona` |
| `deletePersona(id)` | `DELETE /personas/{id}` | `delete_persona` |
| `listMemories(personaId?)` | `GET /memories?persona_id=` | `list_memories` |
| `remember(text, personaId?)` | `POST /memories` | `remember` |
| `deleteMemory(id)` | `DELETE /memories/{id}` | `delete_memory` |

DTOs are the wire shapes: `Chat {id, persona_id, created_at}` (there is no
title), `StoredMessage {id, chat_id, message, created_at}`, `Message {role,
content, tool_calls, tool_call_id}`, `ChatResult {chat_id, message, expression,
tool_events, warnings}`, `HealthReport {llm_ok, database_ok, retriever_ok,
details}`, `MemoryEntry {id, persona_id, text, created_at}`. The UI derives a
conversation label from `created_at`. `tool_events` and `warnings` belong to a
turn, not to stored history, so they are shown only for the turn just sent.

`POST /chat/stream` (B6) streams `ChatStreamEvent {type, text, tool_event,
result, error}` Server-Sent Events and the Tauri client renders them as they
arrive. `sendStream(id, personaId, text, onEvent)` passes a Tauri `Channel` as
`onEvent`; the `chat_stream` command reads the chunked response incrementally
in Rust (`http_uds::stream`) and pushes every frame, so `onEvent` sees each
`delta` and `tool` event while the turn is still generating and the closing
`done`. The promise resolves with the `done` result and rejects with
`BackendError` for a pre-flight status (`400`/`501`/…) or a mid-stream `error`
frame — that frame becomes the rejected error instead of an event, like the
Python client — and a stream that ends before `done` is rejected as
`transport_error`. `send()` / `POST /chat` stay the non-streaming call; a view
picks one per turn, and `MockClient.sendStream` replays the same events in
memory. `DiagnosticsReport.streaming` reports the backend capability.

## Socket and errors

`http_uds::socket_path()` resolves the endpoint the way the server does:
`ASSISTANT_TRANSPORT__SOCKET_PATH` (the backend's `transport.socket_path`) →
`ASSISTANT_SOCKET_PATH` (short alias for the app) →
`$XDG_RUNTIME_DIR/assistant/api.sock` → `/tmp/assistant-<uid>/api.sock`.
`scripts/dev.fish` asks the backend's settings loader for the path and exports
both variables, so a custom socket is shared without extra setup. Browser
`fetch` cannot open a Unix socket, so HTTP lives in Rust behind the commands and
no generic shell command or HTTP proxy is exposed. A non-2xx response is decoded
from the shared `{code, message}` envelope and rejected; `tauriClient.ts`
rebuilds it as `BackendError` so views can show the code. Connection failures
become `code: "transport_error"`. An unexpected backend exception arrives as
`code: "internal_error"` with the exception type/message and a request id; the
matching traceback is in the backend log.

## Logging

Rust logs every exchange to stderr as one line, visible in the `tauri dev`
terminal: `[transport] POST /chat -> 200 (12.3 ms)` on success and
`[transport] POST /chat !! memory_index_error: … (…)` on failure. A streamed
turn is written once, when the stream ends: `[transport] POST /chat/stream ->
200 (812.4 ms, 45 events)`, with the whole turn's duration and the number of
forwarded frames (a failure logs the same `!! code: message` line). It logs the
method, path, status, duration and count only — never the request body or the
response body. `tauriClient.ts` logs `[client] <command> ok (…)` with
`console.debug` (`chat_stream` adds its event count) and failures with
`console.error`, which appear in the WebView developer console.
The backend side (request ids, LLM and database tags) is described in the root
README `Logging` section.

## Persona editor

Expression mappings are edited as separate **name** and **image path** rows; the
image button fills the path through the native dialog and never rewrites the
mapping as text. `description`, `personality` and `system_prompt` have an expand
button that opens a viewport-sized editor for long text. The native file dialog
requires Tauri; the browser preview tells the user to paste an absolute path
instead.

One persona per chat. Do not enable edit/delete-message/regenerate/fork until the
backend exposes them. The Qt bridge is not required by Tauri but is intended to
realise the same contract.
