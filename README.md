# Personalized AI assistant

Early-stage Linux-first project for a modular, configuration-driven AI assistant. Application-first modular monolith; architectural direction is agreed, detailed interfaces and implementation are pending.

Start with [Manifesto](docs/MANIFESTO.md), [Architecture](docs/ARCHITECTURE.md) and [TODO](TODO.md). For contributors and AI agents, see [AGENTS.md](AGENTS.md).

## Development setup

Enter the Nix shell with `nix-shell`, then run `poetry install`. Dependencies install into an in-project `.venv` (Python 3.13). Settings are validated at startup and read from `config.json` (override with `ASSISTANT_CONFIG_FILE`); secrets such as `llm.api_key` (`SecretStr`) must come from `ASSISTANT_LLM__API_KEY` and never be committed. `pre-commit install` enables the local hooks: ruff, ruff format and mypy run on commit, pytest on push. The hooks call `scripts/precommit.sh`, which uses the in-project `.venv` first and falls back to `poetry run` then `nix-shell --run`, so they work from a shell without Poetry on `PATH`; `docs/` is excluded from the whitespace check. Run the checks by hand with `poetry run pytest`, `poetry run ruff format --check src tests`, `poetry run ruff check src tests` and `poetry run mypy src`. License selection is still pending (ADR-005).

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

# 2. providers: retriever_ok=false is expected until the RAG adapter lands
curl -s --unix-socket "$SOCK" http://localhost/health | jq

# 3. startup seeded the default persona
curl -s --unix-socket "$SOCK" http://localhost/personas | jq '.[].id'

# 4. one pipeline turn (needs a reachable Ollama and a pulled llm.model)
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

### What you will see while the RAG adapter is a stub

- `GET /memories` stays `[]` and `POST /memories` answers `500`: the memory layer ends in `RagRetriever.index_text`, which raises `NotImplementedError` until [RAG_EDIT_PLAN.md](docs/architecture/RAG_EDIT_PLAN.md) is implemented. A chat turn degrades instead — the same failure shows up as a `warnings` entry in its `200` response.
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

## Branching and commits

Work lands as `feature/<slug>` → `dev` → `main`; `main` holds released states only. Commit subjects start with one of `feature`, `fix`, `tests`, `docs` or `release`, checked by the `commit-msg` hook — enable it once per clone from the Nix environment with `nix-shell --run "pre-commit install --hook-type commit-msg"`. Existing history keeps its old messages. Releases are annotated `vX.Y.Z` tags on `main`. Branch model, label scopes, examples and the release procedure are in [docs/WORKFLOW.md](docs/WORKFLOW.md).
