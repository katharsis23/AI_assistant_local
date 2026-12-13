# Personalized AI assistant

Early-stage Linux-first project for a modular, configuration-driven AI assistant. Application-first modular monolith; architectural direction is agreed, detailed interfaces and implementation are pending.

Start with [Manifesto](docs/MANIFESTO.md), [Architecture](docs/ARCHITECTURE.md) and [TODO](TODO.md). For contributors and AI agents, see [AGENTS.md](AGENTS.md).

## Development setup

Enter the Nix shell with `nix-shell`, then run `poetry install`. Dependencies install into an in-project `.venv` (Python 3.13). Settings are validated at startup and read from `config.json` (override with `ASSISTANT_CONFIG_FILE`); secrets such as `llm.api_key` (`SecretStr`) must come from `ASSISTANT_LLM__API_KEY` and never be committed. `pre-commit install` enables the local hooks: ruff, ruff format and mypy run on commit, pytest on push. The hooks call `scripts/precommit.sh`, which uses the in-project `.venv` first and falls back to `poetry run` then `nix-shell --run`, so they work from a shell without Poetry on `PATH`; `docs/` is excluded from the whitespace check. Run the checks by hand with `poetry run pytest`, `poetry run ruff format --check src tests`, `poetry run ruff check src tests` and `poetry run mypy src`. `tests/test_memory.py` currently fails at collection because it still imports a class the memory refactor removed, so run `pytest --ignore=tests/test_memory.py` until that module is rewritten or deleted (tracked in [TODO](TODO.md), "Deferred"). License selection is still pending (ADR-005).

## Running the API

`python -m assistant.adapters.fastapi` starts the FastAPI adapter on a Unix domain socket (default `$XDG_RUNTIME_DIR/assistant/api.sock`, mode `0600`; no TCP port is opened, ADR-023). Startup migrates the database and seeds the default persona, and the process stops with a typed error if either step fails (ADR-024). Put `transport.socket_path` in `config.json` or `ASSISTANT_TRANSPORT__SOCKET_PATH` in the environment to move the socket; `transport.tcp_debug` opens a loopback port for debugging only. See [docs/architecture/TRANSPORT_UI.md](docs/architecture/TRANSPORT_UI.md) for the routes and the error envelope.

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
INFO:     Serving the assistant API on the Unix socket /run/user/1000/assistant/api.sock (mode 0600).
INFO:     Started server process [1234]
INFO:     Application startup complete.
```

### Manual smoke test

`curl` speaks Unix sockets directly (`--unix-socket`), so no extra client is needed; the URL host is ignored, `localhost` is a placeholder. Examples are bash/zsh — under fish replace the `SOCK=` line with `set SOCK ...`. In a second terminal:

```bash
SOCK=${ASSISTANT_TRANSPORT__SOCKET_PATH:-$XDG_RUNTIME_DIR/assistant/api.sock}

# 1. the socket exists and is private (mode comes from transport.socket_mode)
ls -l "$SOCK"                                  # srw------- ... api.sock

# 2. providers: llm_ok/database_ok are real probes; retriever_ok is false while
#    the retriever is a skeleton (see "Memory and retrieval" below)
curl -s --unix-socket "$SOCK" http://localhost/health | jq

# 3. startup seeded the default persona
curl -s --unix-socket "$SOCK" http://localhost/personas | jq '.[].id'

# 4. one pipeline turn: it currently stops at recall with a 500 (skeleton
#    retriever, see "Memory and retrieval"); a reachable Ollama with the pulled
#    llm.model is the second prerequisite
curl -s --unix-socket "$SOCK" -H 'Content-Type: application/json' \
  -d '{"persona_id": "default", "text": "Say hello in three words."}' \
  http://localhost/chat | jq '.chat_id, .message.message.content'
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

**Status: not implemented in this tree.** `memory/rag_adapter.py` still holds the
skeleton: `RagRetriever` raises `NotImplementedError` for `retrieve`,
`index_text`, `delete` and `delete_where`, and `documentation-helper` is not a
dependency of `pyproject.toml` yet — [RAG_EDIT_PLAN.md](docs/architecture/RAG_EDIT_PLAN.md)
is the plan for the library side. Until it lands:

- `GET /health` answers `200` with `retriever_ok: false` and the exception in
  `details.retriever`.
- `POST /chat` persists the user turn, then fails while building context and
  returns a plain `500` (`NotImplementedError` is not an `AssistantError`, so it
  bypasses the typed envelope).
- `POST /memories` and `DELETE /chats/{id}` fail the same way.
- Chats, personas and message history never touch the retriever and work.

The design is retrieval-only: the chat pipeline recalls facts and dialogue through `MemoryService` and never calls a RAG answer pipeline. The rest of this section describes the intended behaviour and how to configure it once the adapter is implemented.

`RagRetriever` will import the `documentation-helper` package in-process; the package is meant to be declared in `pyproject.toml` as a PEP 508 git dependency, so `poetry install` would install it and a library change would need `poetry lock`. For local development without installing, `PYTHONPATH=../AI_documentation_helper/src` is the intended escape hatch. The planned `config.json` shape:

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
  nothing is persisted.
- A chat turn fails at recall with `config_error`/`memory_index_error` before
  generation when the library or `provider_config` is broken; an indexing
  failure after a successful answer still yields `200` with a `warnings` entry
  (EC-11).
- `GET /memories` keeps listing the facts stored in the assistant database.
- `health()` will not detect a broken retriever: its `top_k=0` probe returns `[]`
  before the library is touched, so `retriever_ok` will stay `true` even when the
  library or `provider_config` is broken — the failure surfaces on the first real
  recall as `memory_index_error`/`config_error`.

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

## Running the desktop client

The Qt client is a separate process that talks to the same Unix socket as any other client ([docs/architecture/QT_CLIENT.md](docs/architecture/QT_CLIENT.md)). Qt must come from the Nix shell: the PySide6 pip wheel does not load on NixOS, and mixing it with Nix Qt plugins breaks QML loading.

Start the server in one terminal:

```bash
nix-shell -I nixpkgs=flake:nixpkgs          # PySide6 6.11.1, qasync, the QML tools
PYTHONPATH=src python -m assistant.adapters.fastapi
```

Start the side panel in another terminal, from the repository root:

```bash
nix-shell -I nixpkgs=flake:nixpkgs
PYTHONPATH=src python -m assistant.adapters.qt.app
```

The `-I nixpkgs=flake:nixpkgs` flag is only needed when the `<nixpkgs>` channel is not installed; plain `nix-shell` is equivalent otherwise.

`PYTHONPATH=src` is what makes `assistant` importable inside the shell: `poetry install` targets the in-project `.venv`, which deliberately carries no Qt. `ASSISTANT_CONFIG_FILE` and the `ASSISTANT_*` overrides apply to the client as well, so it can be pointed at a scratch instance:

```bash
ASSISTANT_TRANSPORT__SOCKET_PATH=/tmp/assistant-dev/api.sock \
  PYTHONPATH=src python -m assistant.adapters.qt.app
```

The client loads `assistant-ui/qml/AppShell.qml` in place (override the directory with `ASSISTANT_QML_DIR`), registers the `QmlBridge` as the `backend` context property and sets `QT_QUICK_CONTROLS_STYLE=Basic` itself. Closing the window quits the process and closes the HTTP client; the client never starts or stops the server. History, persona and memory panels read real data, but sending a message still fails at recall with a `500` while the retriever is a skeleton (see "Memory and retrieval").

Without a display, confirm that the window and the bridge come up:

```bash
QT_QPA_PLATFORM=offscreen PYTHONPATH=src timeout 5 python -m assistant.adapters.qt.app
```

Nothing is drawn, but the client issues `GET /health`, `/personas` and `/chats` against the socket (visible in the server log) and the `timeout` stops it. The QML prototype also renders on its own, without Python: `cd assistant-ui && QT_QUICK_CONTROLS_STYLE=Basic qml qml/preview/Preview.qml`.

Troubleshooting: a `TransportError` or a missing socket file means the server is not running or was started with a different `transport.socket_path`; a blank window means the QML directory (`ASSISTANT_QML_DIR` or `<repo>/assistant-ui/qml`) lacks `AppShell.qml`/`qmldir`; `Could not find color scheme "BreezeLight"` is Qt platform-theme noise from a headless or offscreen run and is harmless.

## Branching and commits

Work lands as `feature/<slug>` → `dev` → `main`; `main` holds released states only. Commit subjects start with one of `feature`, `fix`, `tests`, `docs` or `release`, checked by the `commit-msg` hook — enable it once per clone from the Nix environment with `nix-shell --run "pre-commit install --hook-type commit-msg"`. Existing history keeps its old messages. Releases are annotated `vX.Y.Z` tags on `main`. Branch model, label scopes, examples and the release procedure are in [docs/WORKFLOW.md](docs/WORKFLOW.md).
