# QmlBridge contract

Context property: `backend`. All slots return immediately; schedule coroutines in Python. All payload signals carry JSON strings from validated Pydantic DTOs; list payloads are JSON arrays (use TypeAdapter for lists). IDs are plain strings. Empty persona filter means None. No Qt imports in AssistantClient.

| Slot | Signal |
|---|---|
| health() | healthReady(str) |
| sendMessage(str chatId, str personaId, str text) | messageReady(str) |
| createChat(str personaId) | chatCreated(str) |
| listChats() | chatsLoaded(str) |
| loadHistory(str chatId, int limit) | historyLoaded(str chatId, str payload) |
| deleteChat(str chatId) | chatDeleted(str chatId) |
| listPersonas() | personasLoaded(str) |
| getPersona(str personaId) | personaLoaded(str) |
| savePersona(str personaJson) | personaSaved(str) |
| deletePersona(str personaId) | personaDeleted(str personaId) |
| listMemories(str personaId) | memoriesLoaded(str) |
| remember(str text, str personaId) | memorySaved(str) |
| deleteMemory(str memoryId) | memoryDeleted(str memoryId) |

All failures: errorOccurred(str), JSON `{ "code": "invalid_request", "message": "..." }`. Validate incoming persona JSON with Persona.model_validate_json. ChatRequest and CreateChatRequest constructed in bridge. Serialize mutations per chat. See original specification for HTTP routes.

Turns are serialised per chat inside `QmlBridge` (one `asyncio.Lock` per `chat_id`), so overlapping sends cannot interleave; the busy state is client-side (`AppShell.busy`). Errors carry only `code`/`message`: a failed operation cannot be correlated with its request, so QML treats an error during a turn as "reload history" instead of retrying.

DTOs are the validated models re-exported by `assistant.api` (checked against the live server, no longer provisional):

| DTO | Fields the UI reads |
|---|---|
| `Chat` | `id`, `persona_id`, `created_at` — **no `title`**; `ChatListPanel` shows the literal `Conversation` and the persona name |
| `Persona` | `id`, `name`, `description`, `personality`, `system_prompt`, `default_expression`, `expressions` (map of expression → image ref) |
| `StoredMessage` | `id`, `chat_id`, `message{role, content, tool_calls, tool_call_id}`, `created_at` — text lives in `message.message.content`; `Backend.toBubbles` flattens it for `MessageBubble` |
| `ChatResult` | `chat_id`, `message: StoredMessage`, `expression{expression_id, image_ref, fallback_used} \| null`, `tool_events[{tool_name, ok, summary}]`, `warnings[]` — `AppShell.onMessageReady` reads `message.message.content` and `expression.image_ref` |
| `MemoryEntry` | `id`, `persona_id`, `text`, `created_at` — `MemoryPanel` reads `text` |
| `HealthReport` | `llm_ok`, `database_ok`, `retriever_ok`, `details` |

`MockBackend` implements the same signals with plain in-memory data for visual testing; it does not validate DTOs.

`getPersona` and `remember` are implemented in the bridge (and in `MockBackend`) for completeness, but the current QML never calls them: `PersonaPanel` edits whichever object came out of `listPersonas` and saves it with `PUT /personas/{id}` (QML generates the id for a new persona; the route is an upsert and rejects a body/path id mismatch), and memory creation is not exposed in the UI yet, so `personaLoaded` and `memorySaved` have no handler. The `onActiveChanged` handler in `AppShell.qml` listens to the `Theme` singleton (persisted through `QtCore.Settings`), not to a bridge signal.
