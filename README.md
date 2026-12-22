# Personalized AI assistant

Early-stage Linux-first project for a modular, configuration-driven AI assistant. Application-first modular monolith; architectural direction is agreed, detailed interfaces and implementation are pending.

Start with [Manifesto](docs/MANIFESTO.md), [Architecture](docs/ARCHITECTURE.md) and [TODO](TODO.md). For contributors and AI agents, see [AGENTS.md](AGENTS.md).

## Development setup

Enter the Nix shell with `nix-shell`, then run `poetry install`. Dependencies install into an in-project `.venv` (Python 3.13). Settings are validated at startup and read from `config.json` (override with `ASSISTANT_CONFIG_FILE`); secrets such as `llm.api_key` (`SecretStr`) must come from `ASSISTANT_LLM__API_KEY` and never be committed. `pre-commit install` enables the local hooks: ruff, ruff format and mypy run on commit, pytest on push. The hooks call `scripts/precommit.sh`, which uses the in-project `.venv` first and falls back to `poetry run` then `nix-shell --run`, so they work from a shell without Poetry on `PATH`; `docs/` is excluded from the whitespace check. Run the checks by hand with `poetry run pytest`, `poetry run ruff format --check src tests`, `poetry run ruff check src tests` and `poetry run mypy src`. License selection is still pending (ADR-005).

## Running the API

`python -m assistant.adapters.fastapi` starts the FastAPI adapter on a Unix domain socket (default `$XDG_RUNTIME_DIR/assistant/api.sock`, mode `0600`; no TCP port is opened, ADR-023). Startup migrates the database and seeds the default persona, and the process stops with a typed error if either step fails (ADR-024). Put `transport.socket_path` in `config.json` or `ASSISTANT_TRANSPORT__SOCKET_PATH` in the environment to move the socket; `transport.tcp_debug` opens a loopback port for debugging only. For development, `fish scripts/dev.fish` starts this service together with the Tauri client (`--web` for the browser preview). See [docs/architecture/TRANSPORT_UI.md](docs/architecture/TRANSPORT_UI.md) for the routes and the error envelope.

### Start it

```bash
poetry run python -m assistant.adapters.fastapi
```

The runner takes no flags — settings come from `config.json` plus `ASSISTANT_*` overrides, so a scratch instance is one line away (handy when you do not want to touch your own history):

```bash
ASSISTANT_TRANSPORT__SOCKET_PATH=/tmp/assistant-dev/api.sock \
ASSISTANT_DATABASE__PATH=/tmp/assistant-dev/assistant.db \
  poetry run python -m assistant.adapters.fastapi
```

Without `XDG_RUNTIME_DIR` the socket falls back to `/tmp/assistant-<uid>/api.sock`. The runner logs the endpoint it bound, so the path can be copied straight from its output:

```text
14:26:43 INFO    assistant.server: Serving the assistant API on the Unix socket /run/user/1000/assistant/api.sock (mode 0600).
INFO:     Started server process [1234]
INFO:     Application startup complete.
14:26:43 INFO    assistant.server: assistant application ready
14:26:44 INFO    assistant.server: [c26d8364] GET /health -> 200 (6.9 ms)
```

Each request gets one structured line with a request id; the `Logging` section
below lists the subsystem tags and the `DEBUG` mode.

### Manual smoke test

`curl` speaks Unix sockets directly (`--unix-socket`), so no extra client is needed; the URL host is ignored, `localhost` is a placeholder. Examples are bash/zsh — under fish replace the `SOCK=` line with `set SOCK ...`. In a second terminal:

```bash
SOCK=${ASSISTANT_TRANSPORT__SOCKET_PATH:-$XDG_RUNTIME_DIR/assistant/api.sock}

# 1. the socket exists and is private (mode comes from transport.socket_mode)
ls -l "$SOCK"                                  # srw------- ... api.sock

# 2. providers: llm_ok/database_ok/retriever_ok are real probes. The current
#    RagRetriever is still a skeleton (TODO.md, "Known defect"), so retriever_ok
#    is false and details explains why; see "Memory and retrieval" below.
curl -s --unix-socket "$SOCK" http://localhost/health | jq

# 3. startup seeded the default persona
curl -s --unix-socket "$SOCK" http://localhost/personas | jq '.[].id'

# 4. one pipeline turn (needs a reachable Ollama and a pulled llm.model)
curl -s --unix-socket "$SOCK" -H 'Content-Type: application/json' \
  -d '{"persona_id": "default", "text": "Say hello in three words."}' \
  http://localhost/chat | jq '.chat_id, .message.message.content'
```

```bash
# 5. the same turn streamed as Server-Sent Events (B6; `-N` disables curl buffering).
#    Frames are `data: {ChatStreamEvent JSON}`: `delta` text, `tool` events, a
#    closing `done` with the persisted ChatResult, or `error` if it fails late.
#    Set `llm.provider_config.streaming` to false to force a one-event answer
#    instead (the endpoint then refuses with 501 and clients use POST /chat).
curl -sN --unix-socket "$SOCK" -H 'Content-Type: application/json' \
  -d '{"persona_id": "default", "text": "Say hello in three words."}' \
  http://localhost/chat/stream
```

Reuse the `chat_id` printed by step 4 to read the history back, and check both error shapes:

```bash
CHAT_ID=<chat_id from step 4>
curl -s --unix-socket "$SOCK" "http://localhost/chats/$CHAT_ID/messages?limit=5" \
  | jq -r '.[] | "\(.message.role): \(.message.content)"'

curl -s -w ' %{http_code}\n' --unix-socket "$SOCK" http://localhost/personas/nope
# {"code":"not_found","message":"Persona 'nope' was not found."} 404
curl -s -w ' %{http_code}\n' --unix-socket "$SOCK" -H 'Content-Type: application/json' \
  -d '{}' http://localhost/chat
# {"code":"invalid_request","message":"body.persona_id: Field required; ..."} 422
```

Any other socket-aware client works too, for example `httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=str(sock)))`.

### Memory and retrieval

> **Status (2026-12-13):** `src/assistant/memory/rag_adapter.py` is implemented:
> it imports `documentation-helper` lazily, builds the library's `RagRetriever`
> from `rag.provider_config` and maps results to `RetrievedChunk`. The library
> still has to be installed — it is not declared in `pyproject.toml` yet (see
> [RAG_EDIT_PLAN.md](docs/architecture/RAG_EDIT_PLAN.md#distribution)) — so use
> the wheel or `PYTHONPATH=../AI_documentation_helper/src` in development.
> `GET /health` reports `retriever_ok: true` even when the backend is
> unconfigured, because the `top_k=0` probe returns before the library is
> touched; a broken backend surfaces on the first real recall as
> `config_error`/`memory_index_error`.

Memory is retrieval-only: `RagRetriever` imports the
`documentation-helper` package in-process and never calls its answer pipeline.
`documentation-helper` is not declared in `pyproject.toml` yet: install it from
its repository (a PEP 508 git reference, as described in
[RAG_EDIT_PLAN.md](docs/architecture/RAG_EDIT_PLAN.md#distribution)) or run with
`PYTHONPATH=../AI_documentation_helper/src` in development. Configure the
backend in `config.json`:

```json
"rag": {
  "retriever": "rag",
  "top_k": 5,
  "provider_config": {
    "db_provider": "sqlite",
    "db_path": "data/rag_store.db",
    "uploads_dir": "data/rag_uploads",
    "embedding_provider": "ollama",
    "embedding_model": "bge-m3",
    "embedding_url": "http://localhost:11434",
    "embedding_dim": 1024
  }
}
```

`embedding_model` is required and is independent of `llm.model`: a chat model
cannot produce embeddings. Without an importable library or a valid
`provider_config`:

- `POST /memories` answers `500 memory_index_error` (or `config_error`) and
  nothing is persisted when the library or `provider_config` is broken.
- A chat turn fails at recall with `config_error`/`memory_index_error` before
  generation when the library or `provider_config` is broken; an indexing
  failure after a successful answer still yields `200` with a `warnings` entry
  (EC-11).
- `GET /memories` keeps listing the facts stored in the assistant database.
- `health()` cannot detect a broken retriever: its `top_k=0` probe returns `[]`
  before the library is touched, so `retriever_ok` stays `true` even when the
  library or `provider_config` is broken — the failure surfaces on the first
  real recall as `memory_index_error`/`config_error`.

Recall is filtered by `kind`, `persona_id`, `chat_id` and `message_id`. A global
fact uses the `__global__` sentinel tag (the store drops `None` values) and is
merged scoped-first with the persona's own facts, so global facts reach every
persona without leaking a persona's private facts (EC-14, EC-16). Every chat turn
injects the recalled facts and persona dialogue not already in history as
delimited *background data*, and `DELETE /chats/{id}` purges that chat's turn
embeddings. The filter runs after the vector scan, so a very selective filter
costs a full scan (tens of milliseconds unfiltered, a few hundred for a rare match
on a large store); measurements, the KNN `k` cap and the remaining library limits
are in [docs/architecture/RAG_EDIT_PLAN.md](docs/architecture/RAG_EDIT_PLAN.md).

### Other behaviour

- An LLM that is down or misconfigured (model not pulled, wrong `llm.provider_config.url`) produces a typed `provider_unavailable`/`provider_error` envelope instead of a traceback on the wire.
- `GET /chats/<unknown>/messages` answers `200 []`; only unknown personas produce `not_found`.

### Socket lifecycle

```bash
export ASSISTANT_TRANSPORT__SOCKET_PATH=/tmp/assistant-dev/api.sock
SOCK=$ASSISTANT_TRANSPORT__SOCKET_PATH
poetry run python -m assistant.adapters.fastapi &   # instance one
poetry run python -m assistant.adapters.fastapi     # exits 1: TransportError "Another server is already listening on ...; stop it first (EC-10)"
kill -9 "$(pgrep -f assistant.adapters.fastapi)"    # leaves a stale socket file behind
poetry run python -m assistant.adapters.fastapi &   # replaces the stale file and serves again
kill -TERM "$(pgrep -f assistant.adapters.fastapi)" # clean shutdown; the socket is removed
ls "$SOCK"                                          # No such file or directory
```

The `pgrep` calls match every instance of the module, so stop your normal server (or check the `pgrep` output first) before running this block.

`pytest tests/test_transport_socket.py tests/test_fastapi_transport.py tests/test_api_smoke.py -q` automates the same checks.

## Logging

The backend configures the standard-library logger once at startup
(`assistant.logging.configure_logging`). Every line carries its subsystem in the
logger name, and `INFO` never contains prompts, replies, arguments or secrets:

| Logger | What it reports |
|---|---|
| `assistant.server` | startup/shutdown and one line per API request: `[1a2b3c4d] POST /chat -> 200 (12.3 ms)` |
| `assistant.transport` | Python `ClientAdapter` calls (scripts; the future Qt bridge) |
| `assistant.core` | chat turns and tool-loop iterations |
| `assistant.llm` | provider, model, message/tool counts, finish reason and duration; provider HTTP errors |
| `assistant.database` | store open/migrations and per-operation timings; SQL failures with tracebacks |
| `assistant.retriever` | recall/index/purge calls and RAG adapter failures |
| `assistant.tools` | tool calls, outcomes and timings (arguments and output at `DEBUG`) |

`ASSISTANT_LOG_LEVEL=DEBUG` (or `configure_logging("DEBUG")`) adds truncated
prompt/reply previews and per-operation timings. Treat it as a local debugging
mode: prompts may contain personal data. In the Tauri client the Rust transport
prints `[transport] POST /chat -> 200 (…)` to the `tauri dev` terminal (a
streamed turn logs `[transport] POST /chat/stream -> 200 (… ms, N events)` once
the stream ends) and the
TypeScript client logs `[client]` command timings to the WebView console.

An unexpected exception no longer becomes a bare `500 Internal Server Error`: it
is logged with its traceback and returned as the shared envelope
`{"code":"internal_error","message":"RuntimeError: … (request 1a2b3c4d)"}`. The
`X-Request-ID` header carries the same id, so a client error can be matched to
the backend log. With `fish scripts/dev.fish` the backend log is mirrored into
the launcher terminal automatically (file:
`/tmp/assistant-dev-backend-<uid>.log`).

## Branching and commits

Work lands as `feature/<slug>` → `dev` → `main`; `main` holds released states only. Commit subjects start with one of `feature`, `fix`, `tests`, `docs` or `release`, checked by the `commit-msg` hook — enable it once per clone from the Nix environment with `nix-shell --run "pre-commit install --hook-type commit-msg"`. Existing history keeps its old messages. Releases are annotated `vX.Y.Z` tags on `main`. Branch model, label scopes, examples and the release procedure are in [docs/WORKFLOW.md](docs/WORKFLOW.md).
