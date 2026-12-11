# Personalized AI assistant

Early-stage Linux-first project for a modular, configuration-driven AI assistant. Application-first modular monolith; architectural direction is agreed, detailed interfaces and implementation are pending.

Start with [Manifesto](docs/MANIFESTO.md), [Architecture](docs/ARCHITECTURE.md) and [TODO](TODO.md). For contributors and AI agents, see [AGENTS.md](AGENTS.md).

## Development setup

Enter the Nix shell with `nix-shell`, then run `poetry install`. Dependencies install into an in-project `.venv` (Python 3.13). Settings are validated at startup and read from `config.json` (override with `ASSISTANT_CONFIG_FILE`); secrets such as `llm.api_key` (`SecretStr`) must come from `ASSISTANT_LLM__API_KEY` and never be committed. `pre-commit install` enables the local hooks: ruff, ruff format and mypy run on commit, pytest on push. The hooks call `scripts/precommit.sh`, which uses the in-project `.venv` first and falls back to `poetry run` then `nix-shell --run`, so they work from a shell without Poetry on `PATH`; `docs/` is excluded from the whitespace check. Run the checks by hand with `poetry run pytest`, `poetry run ruff format --check src tests`, `poetry run ruff check src tests` and `poetry run mypy src`. License selection is still pending (ADR-005).

## Running the API

`python -m assistant.adapters.fastapi` starts the FastAPI adapter on a Unix domain socket (default `$XDG_RUNTIME_DIR/assistant/api.sock`, mode `0600`; no TCP port is opened, ADR-023). Startup migrates the database and seeds the default persona, and the process stops with a typed error if either step fails (ADR-024). Put `transport.socket_path` in `config.json` or `ASSISTANT_TRANSPORT__SOCKET_PATH` in the environment to move the socket; `transport.tcp_debug` opens a loopback port for debugging only. Talk to it with a socket-aware client, for example `httpx.HTTPTransport(uds=...)`. See [docs/architecture/TRANSPORT_UI.md](docs/architecture/TRANSPORT_UI.md) for the routes and the error envelope.

## Branching and commits

Work lands as `feature/<slug>` → `dev` → `main`; `main` holds released states only. Commit subjects start with one of `feature`, `fix`, `tests`, `docs` or `release`, checked by the `commit-msg` hook — enable it once per clone from the Nix environment with `nix-shell --run "pre-commit install --hook-type commit-msg"`. Existing history keeps its old messages. Releases are annotated `vX.Y.Z` tags on `main`. Branch model, label scopes, examples and the release procedure are in [docs/WORKFLOW.md](docs/WORKFLOW.md).
