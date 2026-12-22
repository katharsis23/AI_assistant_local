# Qt/QML desktop client

**Status:** implemented for `TODO.md` §12 step 6b and validated headless on NixOS
with Qt 6.11.1 / PySide6 6.11.1 against a live Unix-socket server.
`client.py`, `bridge.py` and `app.py` exist, with `tests/test_qt_client.py`
(Qt-free) and `tests/test_qt_bridge.py` (skips without PySide6). Remaining gaps
are listed in §19. Decisions referenced: ADR-023 (transport and strictly typed
bridge), `TRANSPORT_UI.md`, `CLASS_DIAGRAM.md` §12.

## 1. Purpose and scope

The reference desktop client is a compact Qt/QML application that talks to the
FastAPI transport over the local Unix domain socket. It is split into a
**transport-independent typed client**, a **Qt bridge**, and a
**window/entry point**, so another frontend (a web UI, a CLI, a future mobile
shell) can reuse the client without importing Qt.

In scope: chat and history, message actions (delete, edit user messages,
regenerate, branch), personas and expression images, one persona per chat,
memory inspection/deletion, client-side settings and theming, a side-panel
window.

Out of scope for this step (recorded in `TODO.md`): streaming in the Qt bridge
(`ClientAdapter.chat_stream` already streams at the transport level, wiring it
into `QmlBridge` is a B6 follow-up); a
fullscreen/side-view switcher; a custom theme editor; the backend operations
behind message edit/delete/regenerate/branch (§11 specifies them); memory
editing (ADR-017).

## 2. Process and transport model

The client is a **separate process** from the API server and reaches it through
the Unix domain socket served by `assistant.adapters.fastapi.server` (ADR-023):

- Endpoint: `httpx.AsyncHTTPTransport(uds=str(socket_path))` with
  `base_url="http://localhost"`.
- Path resolution is shared with the server:
  `assistant.adapters.fastapi.server.resolve_socket_path(settings.transport)`
  (honours `transport.socket_path`, otherwise
  `$XDG_RUNTIME_DIR/assistant/api.sock`, then the per-user fallback). The
  client never hard-codes a path.
- `transport.tcp_debug` (loopback only) is a debugging fallback; the client
  accepts an explicit base URL for that case.
- The server is started separately (`python -m assistant.adapters.fastapi`).
  Whether the UI owns the server process is an open question (§18); the MVP
  does not start or stop it.

## 3. Layers and allowed imports

```mermaid
flowchart LR
    QML[QML views] --> BR["QmlBridge<br/>QObject slots/signals"]
    BR --> CL["AssistantClient<br/>async, httpx UDS"]
    CL --> API[(FastAPI over UDS)]
    WIN["run() in app.py"] --> QML
    WIN --> BR
```

| Layer | Module | Imports Qt? | Responsibility |
|---|---|---|---|
| Typed client | `assistant.adapters.qt.client` (`AssistantClient`) | No | HTTP/UDS calls, DTO in/out, `ErrorResponse` → `AssistantError` |
| Bridge | `assistant.adapters.qt.bridge` (`QmlBridge`) | Yes | QML slots/signals, asyncio integration, DTO↔JSON at the QML boundary |
| Application | `assistant.adapters.qt.app` (`run`, `_close_client`) | Yes | `QGuiApplication`/qasync loop/`QQmlApplicationEngine`, QML location, lifecycle |

Rules (`DEV_RULES.md` rule 7): the bridge and client call only `assistant.api`
or the HTTP surface and never import core, persistence, providers or routes.
Only `bridge.py` and `app.py` import Qt; `client.py` must stay importable and
testable without Qt.

## 4. Strictly typed contract

Every request and response payload is one of the validated Pydantic DTOs shared
with the HTTP routes (ADR-023). No ad-hoc dicts cross a layer boundary.

- **Python side:** slot arguments and return values are annotated with DTOs
  (`ChatRequest`, `ChatResult`, `Persona`, …); the bridge builds the DTO and
  lets Pydantic validate it.
- **QML side:** QML cannot hold Pydantic objects, so the bridge serialises a
  DTO with `dto.model_dump_json()` and QML decodes that JSON. Incoming JSON is
  validated back with `Model.model_validate_json(...)`; malformed input becomes
  `invalid_request`, never an unvalidated dict.
- Two helpers in `bridge.py` centralise this: `_emit(signal, dto)` and
  `_parse(model, payload)`. Tests assert the round-trip.

## 5. AssistantClient (transport-independent)

`client.py` wraps `httpx` and is the only place that knows the wire protocol.
It exposes one coroutine per operation, mirroring the routes and reusing their
DTOs:

```python
class AssistantClient:
    def __init__(
        self, *, socket_path: Path | None = None, base_url: str | None = None
    ) -> None: ...
    async def __aenter__(self) -> AssistantClient: ...
    async def __aexit__(self, *exc: object) -> None: ...

    async def health(self) -> HealthReport: ...
    async def chat(self, request: ChatRequest) -> ChatResult: ...
    async def create_chat(self, request: CreateChatRequest) -> Chat: ...
    async def list_chats(self) -> list[Chat]: ...
    async def get_history(
        self, chat_id: str, limit: int = 50
    ) -> list[StoredMessage]: ...
    async def delete_chat(self, chat_id: str) -> None: ...
    async def list_personas(self) -> list[Persona]: ...
    async def get_persona(self, persona_id: str) -> Persona: ...
    async def save_persona(self, persona: Persona) -> Persona: ...
    async def delete_persona(self, persona_id: str) -> None: ...
    async def list_memories(
        self, persona_id: str | None = None
    ) -> list[MemoryEntry]: ...
    async def remember(self, request: RememberRequest) -> MemoryEntry: ...
    async def delete_memory(self, memory_id: str) -> None: ...
```

- One owned `httpx.AsyncClient`, closed by `__aexit__`/`aclose()`; a single
  timeout policy aligned with the pipeline (60 s per exchange; `chat_stream`
  uses the same value, and the bridge does not consume it yet).
- Response handling: a 2xx body is parsed into the declared DTO; a non-2xx or
  an `ErrorResponse` body raises the matching `AssistantError` subclass by
  stable `code` (`assistant.errors`), falling back to a generic
  `AssistantError`. The codes are the same strings `http_errors.py` maps
  (`invalid_request`, `not_found`, `provider_unavailable`, …).
- A connection failure (no socket file, refused) becomes a `TransportError`
  with an actionable hint to start `python -m assistant.adapters.fastapi`
  (EC-10).
- `save_persona` repeats `persona.id` in the path exactly as
  `PUT /personas/{id}` requires; a mismatch is an `invalid_request` from the
  server, never a second persona.

## 6. QmlBridge (Qt boundary)

`QmlBridge(QObject)` is the single object exposed to QML. It owns the asyncio
loop integration (qasync) and one `AssistantClient`.

- Construction: `QmlBridge(client: AssistantClient, parent: QObject | None = None)`
  with `@Slot`/`@Signal` definitions; registered as the `backend` context
  property in `app.py`.
- Every slot is synchronous from QML's point of view: `_launch` schedules a
  coroutine on the running qasync loop, and `_protect` guarantees it emits
  exactly one result signal **or** one `errorOccurred` signal. Unexpected
  exceptions are logged and reported as a generic `AssistantError`; no
  traceback reaches QML (EC-02).
- `sendMessage` holds one `asyncio.Lock` per `chat_id`, so overlapping turns in
  the same chat cannot interleave. The busy flag that disables the input lives
  in QML (`AppShell.busy`), not in the bridge.

| QML slot | Builds DTO | HTTP | Result signal (DTO JSON) |
|---|---|---|---|
| `health()` | — | `GET /health` | `healthReady(HealthReport)` |
| `sendMessage(chatId, personaId, text)` | `ChatRequest` | `POST /chat` | `messageReady(ChatResult)` |
| `createChat(personaId)` | `CreateChatRequest` | `POST /chats` | `chatCreated(Chat)` |
| `listChats()` | — | `GET /chats` | `chatsLoaded(list[Chat])` |
| `loadHistory(chatId, limit)` | — | `GET /chats/{id}/messages?limit=` | `historyLoaded(chatId, list[StoredMessage])` |
| `deleteChat(chatId)` | — | `DELETE /chats/{id}` | `chatDeleted(chatId)` |
| `listPersonas()` | — | `GET /personas` | `personasLoaded(list[Persona])` |
| `getPersona(personaId)` | — | `GET /personas/{id}` | `personaLoaded(Persona)` |
| `savePersona(personaJson)` | `Persona` | `PUT /personas/{id}` | `personaSaved(Persona)` |
| `deletePersona(personaId)` | — | `DELETE /personas/{id}` | `personaDeleted(personaId)` |
| `listMemories(personaId?)` | — | `GET /memories?persona_id=` | `memoriesLoaded(list[MemoryEntry])` |
| `remember(text, personaId?)` | `RememberRequest` | `POST /memories` | `memorySaved(MemoryEntry)` |
| `deleteMemory(memoryId)` | — | `DELETE /memories/{id}` | `memoryDeleted(memoryId)` |

- Error signal: `errorOccurred(str errorJson)` where the JSON decodes to
  `ErrorResponse` (`code`, `message`). QML shows both and never a traceback
  (EC-02, EC-09). `loadHistory` carries the `chatId` too so a slow response for
  a previously selected chat cannot be applied to the wrong one.
- Signals carry the JSON string of the DTO. The QML side uses a single
  `Backend.parse` helper and typed accessors, not dictionaries assembled ad hoc.

## 7. Application window and entry point

`app.py` is the only place that creates the Qt application and owns the process
lifecycle:

- `run()` sets `QT_QUICK_CONTROLS_STYLE=Basic` before the engine exists, builds
  `QGuiApplication` plus the qasync `QEventLoop`, creates the `AssistantClient`
  for `resolve_socket_path(settings.transport)`, builds `QmlBridge`, registers
  it as the `backend` context property, adds the QML directory to the import
  path and loads `AppShell.qml`. A failed load returns exit code 1.
- QML location: `$ASSISTANT_QML_DIR`, otherwise `<repo>/assistant-ui/qml` — the
  prototype tree is loaded in place, not copied into the package.
- The window itself is an `ApplicationWindow` **declared in QML**, so width,
  palette and window flags stay next to the layout. This is a deviation from the
  earlier sketch of setting flags from Python; the side-panel form factor of §13
  is unchanged, and `Qt.Window`/always-on-top behaviour is QML's to declare.
- Quit path: `aboutToQuit` → `_close_client()` starts `client.aclose()` and
  pumps `processEvents` until the task finishes (bounded at 2 s, then the task
  is cancelled and the descriptors die with the process). This is deliberate:
  qasync rejects a nested `run_until_complete` while `exec()` is on the stack,
  and its single post-`exec()` `processEvents` pass does **not** deliver the
  wake-up, so the common
  `loop.run_until_complete(closed.wait())` recipe raises
  `RuntimeError: Event loop stopped before Future completed` on this stack
  (reproduced with Qt 6.11.1 + qasync 0.28; the pump version exits cleanly).
- It does **not** create or stop the FastAPI server (open question §18).

## 8. QML views

| File | Responsibility |
|---|---|
| `qml/AppShell.qml` | Side-panel window layout, navigation between chat, chats, personas, memory, settings; owns `busy`, `errorText` and the signal handlers |
| `qml/views/ChatView.qml` | Message list with avatar/expression, input, send, per-message actions, tool events/warnings |
| `qml/views/ChatListPanel.qml` | Recent chats (newest first), persona badge, new chat, delete chat |
| `qml/views/PersonaPanel.qml` | Create/edit persona and expression mapping (a panel, not the planned `PersonaDialog.qml`) |
| `qml/views/MemoryPanel.qml` | List memories (optional persona filter), delete |
| `qml/views/SettingsPanel.qml` | Theme selection and read-only backend info |
| `qml/Theme.qml` | Singleton exposing the active theme's colours |
| `qml/Backend.js` | `parse`/`toBubbles`/`avatar`/`imageUrl` helpers shared by the views |
| `qml/components/` | Message bubble, character card, icon button |
| `qml/preview/` | `Preview.qml` + `MockBackend.qml` for running the UI without Python |

- File selection uses QtQuick `FileDialog`; the chosen **absolute path** is
  stored in `Persona.expressions[name]` and displayed with
  `Image { source: "file://" + path }`. No file is copied.
- Per-message actions: delete (all roles), edit (user messages only, disabled
  otherwise), regenerate (assistant), branch (§11). Tool events from
  `ChatResult.tool_events` and `ChatResult.warnings` render inline;
  `ok=false` is a visible warning, not a crash (EC-04).

## 9. Personas and expression images

- One persona per chat is enforced by `Chat.persona_id`; the UI must not offer
  changing a persona on an existing chat — a branch (§11) is the supported
  path.
- The avatar is the image for `Persona.default_expression`
  (`Persona.expressions[...]`); after a turn, `ChatResult.expression.image_ref`
  replaces it when present. A missing expression or file falls back to a
  placeholder (EC-08, EC-12).
- `image_ref` is an opaque file reference (path or URL) chosen by the user; the
  UI never derives a path from model output (EC-12).
- Persona dialog fields map 1:1 to `Persona`: `id`, `name`, `description`,
  `personality`, `system_prompt`, `default_expression`, `expressions`. New
  personas get a generated stable `id`; editing keeps it.

## 10. Chat and persona management

- New chat requires a persona: the user picks an existing one or creates one
  first (§8). The seeded `default` persona may be preselected but is not
  forced.
- Recent chats come from `listChats()` newest first; each row shows the bound
  persona's name and avatar.
- Delete chat asks for confirmation, calls `deleteChat`, then refreshes the
  list; deletion is idempotent server-side.
- Selecting a chat calls `loadHistory(chatId, limit)`.

## 11. Message operations and backend prerequisites

These behaviours are required by the client (see §1) but are **not** in the
current facade/HTTP surface, so this step specifies them and leaves
implementation to a follow-up (`TODO.md`). Semantics chosen: **physical**
deletion — a deleted message leaves the stored history and the context, and its
turn embedding is purged (EC-11).

Proposed additions (not implemented now):

| Concern | DTO | Facade method | Route |
|---|---|---|---|
| Delete one message | — | `delete_message(chat_id, message_id)` | `DELETE /chats/{id}/messages/{message_id}` |
| Edit a user message | `EditMessageRequest{chat_id, message_id, text}` | `edit_message(request) -> StoredMessage` | `PATCH /chats/{id}/messages/{message_id}` |
| Regenerate an answer | `RegenerateRequest{chat_id, message_id?}` | `regenerate(request) -> ChatResult` | `POST /chats/{id}/regenerate` |
| Branch a chat | `ForkChatRequest{chat_id, persona_id}` | `fork_chat(request) -> Chat` | `POST /chats/{id}/fork` |

- Edit is restricted to `Role.user`; a non-user target raises
  `invalid_request`.
- Regenerate replaces the last assistant reply (or the one named by
  `message_id`) and returns a fresh `ChatResult`.
- Branch copies the chat up to a message into a **new** chat with a possibly
  different persona; the source chat is unchanged.
- Every delete/edit/regenerate must purge or reindex the affected turn
  embeddings so stale text cannot resurface (EC-11).

Until these exist, the UI renders the actions but they are disabled or
feature-flagged; the QML hooks stay in place so enabling them later is not a
rewrite.

## 12. Client settings and theming

- Settings here are **client-side only**; backend configuration (`config.json`,
  `Settings`) stays file-based and immutable at runtime (`TRANSPORT_UI.md`).
  `SettingsPanel` may show read-only provider/model/socket info.
- Themes are snapshotted to `$XDG_CONFIG_HOME/assistant/themes.json`
  (development fallback: `data/themes.json`). Schema:

```json
{
  "version": 1,
  "active_theme": "default",
  "themes": {
    "default": {
      "background": "#1e1e2e",
      "surface": "#2a2a3c",
      "text": "#e0e0e0",
      "muted": "#a0a0b0",
      "accent": "#89b4fa",
      "user_bubble": "#3a3a55",
      "assistant_bubble": "#2a2a3c",
      "error": "#f38ba8"
    }
  }
}
```

- `Theme.qml` is a singleton with one property per key; `active_theme` selects
  the palette. A missing or malformed file falls back to the built-in `default`
  palette (never crash).
- **Not implemented yet:** `Theme.qml` carries the three palettes inline and no
  `themes.json` is read; only the selection persists (`QtCore.Settings`,
  `activeTheme`). The file format above is the planned extension point.
- A custom theme editor is out of scope; a new theme is added by editing
  `themes.json`.

## 13. Window form factor

The MVP is a **side-panel** window: a compact vertical column (about 360–440 px
wide), resizable height, optionally always-on-top. Fullscreen, docked-side and
multi-view layouts are out of scope; no `WindowMode` abstraction is added
pre-emptively — simple code now, an enum only when a second mode exists.

## 14. Dependencies and environment

- `pyproject.toml`: `PySide6` and `qasync` are declared in the **`qt` optional
  dependency group**, not in the core dependencies, so a server-only install
  never pulls Qt and `client.py` stays importable (`poetry install` /
  `poetry install --extras qt`). Both licences are compatible with MIT
  (ADR-005). `httpx` is already a core dependency and is reused for the UDS
  client.
- **NixOS:** PySide6 pip wheels do not run here — their bundled binaries expect
  a loader layout NixOS does not provide (`libstdc++`, `zlib`, `libGL`, `xcb`
  and `glib` all fail to resolve). Qt is provisioned from nixpkgs instead:
  `shell.nix` builds a single `python313.withPackages` from
  `assistant-ui/dependencies.nix`, the inventory shared with the QML preview
  (PySide6 6.11.1, qasync, the Qt runtime and its plugins). The shellHook prints
  the PySide6 version and the launch command, and exports
  `QT_QUICK_CONTROLS_STYLE=Basic`.
- Do not mix pip Qt binaries with Nix Qt plugins; uninstall any `PySide6`,
  `shiboken6` or `qasync` wheel from an existing `.venv` before using the shell.
- Tool versions in the shell are the nixpkgs builds (`ruff` 0.16.3 today) while
  `poetry.lock` is authoritative (`ruff` 0.17.7). When formatting differs
  between the two, follow the lock and say so in the report.
- Development-only and optional: `pytest-qt` was deliberately **not** added;
  the bridge tests use `pytest.importorskip("PySide6")` instead.

## 15. Testing

- `tests/test_qt_client.py` needs **no Qt**: it starts an `ApiServer` on a
  temporary socket with the fakes from `tests/fakes.py`, drives
  `AssistantClient`, and asserts DTO round-trips for every operation. Error
  mapping covers each `code`, a dead socket (`TransportError`), and a malformed
  body (patched `client._send`). 15 tests.
- `tests/test_qt_bridge.py` covers the pure helpers `_parse`, `_dump` and
  `_error_payload` (DTO↔JSON round-trip, malformed JSON → `invalid_request`,
  error envelope). It uses `pytest.importorskip("PySide6")`, so a Qt-free
  environment skips it instead of failing. 6 tests.
- Headless smoke check (manual, not in CI): with
  `python -m assistant.adapters.fastapi` running,
  `QT_QPA_PLATFORM=offscreen python -m assistant.adapters.qt.app` loads
  `AppShell.qml`, issues `GET /health`, `/personas` and `/chats` over the socket
  (`AppShell.refresh()`) and exits through the `aboutToQuit` path with code 0.
  Verified on NixOS with Qt 6.11.1; it is also how the pump-based quit path in
  §7 was proven.
- Not covered yet: interactive Wayland/LayerShell behaviour, theme-file loading,
  and the message operations of §11 (no backend routes).

## 16. Error handling and edge cases

- Every failure emits `errorOccurred` with `ErrorResponse` JSON; the UI shows
  `code` and `message` and never a traceback or secret (EC-02, EC-09).
- A missing or unreachable socket becomes a `TransportError` with a hint to
  start the server (EC-10).
- A missing avatar/expression falls back to a placeholder (EC-08, EC-12);
  empty history and empty chat/persona lists render empty states (EC-03).
- The input is disabled while a turn runs; edits or deletes of the wrong role
  are blocked in the UI and rejected server-side.
- Malformed persona JSON from QML is rejected as `invalid_request` by Pydantic
  and never stored.

## 17. TODO additions

- §12 step 6b: implement `AssistantClient`, `QmlBridge`, `AppWindow` and the
  QML views described here.
- Backend follow-up: `delete_message`, `edit_message` (user-only),
  `regenerate`, `fork_chat`, with DTOs, routes and embedding
  purge/reindex (EC-11).
- Client: `themes.json` loader plus a built-in palette; custom theme editor
  later; optional server lifecycle and additional window modes; decide on
  `pytest-qt`.
- Persona embedding purge (already tracked) stays.

## 18. Risks and open questions

- Qt ↔ asyncio integration via qasync is the main technical risk; a dedicated
  thread with its own loop is the fallback.
- Who owns the API server process (UI autostart vs. the user runs it) is not
  decided; the MVP assumes an already-running server.
- The QML payload shape (JSON strings vs. registered QML value types): JSON
  strings with one parse helper is proposed; revisit if ergonomics suffer.
- `image_ref` path portability (absolute paths break if files move) is
  acceptable for a local MVP and documented here.

## 19. Acceptance criteria

- [x] `AssistantClient` exposes the DTO-typed methods above and passes contract
      tests over a real UDS server (`tests/test_qt_client.py`, no Qt needed).
- [x] `QmlBridge` exposes the slot/signal table and emits `ErrorResponse` on
      failure; no dict payloads (`tests/test_qt_bridge.py`).
- [x] `run()` opens the side panel, registers the bridge and closes the client
      on exit — verified headless against a live server, including the quit path.
- [ ] Chat send/history, persona create/select with an expression file picker,
      memory list/delete and theme selection work end to end. The bridge calls
      and QML handlers exist and were exercised headless, but the interactive
      flow (and a Qt file dialog for expression images) has not been validated.
- [ ] Message delete/edit/regenerate/branch are present in the UI and disabled
      until their backend routes exist. The UI hooks exist; nothing is wired to
      a route yet (§11).
- [ ] Theme snapshots to `themes.json`; today `Theme.qml` keeps the three
      built-in palettes and only the selection persists (via `QtCore.Settings`).
- [x] The core and `AssistantClient` tests pass without Qt; only `bridge.py`
      and `app.py` import Qt.
- [ ] LayerShellQt integration for the real side-panel window (the QML window is
      a plain `ApplicationWindow`; see `assistant-ui/README.md` §"Layer shell").
