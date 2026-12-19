# Configuration and factories

Accepted: one process-wide Pydantic Settings instance, loaded and validated at startup. Core may access it directly. No DI container, hot reload or elaborate Singleton implementation is required.

Recommended: initialize explicitly at startup (or via a cached accessor), avoid import-time I/O, and treat settings as immutable during execution. Tests should be able to supply/reset settings without affecting other tests.

Use straightforward factories for LLM and database providers; map supported names to constructors. A factory is allowed to import concrete adapters. Controllers and orchestration should work against provider contracts, not vendor-specific APIs. Adding a provider may require editing the registry; dynamic package discovery is not an MVP requirement.

Illustrative configuration groups (not a finalized schema):
- `llm`: provider name, model, generation options, credential reference, and a free-form `provider_config` that only the selected adapter validates (endpoint, timeout, declared capabilities).
- `database`: provider (SQLite default), local path.
- `rag`: embedding provider/model, vector storage configuration, retrieval limits.
- `context`: history and context budget.
- `tools`: enabled built-in tools (`enabled`), separately distributed tool modules (`modules`), iteration limit and Markdown output directory.
- `transport`: the Unix socket the FastAPI adapter serves (ADR-023/ADR-024, implemented in `adapters/fastapi/server.py`).

`transport` keys (all optional; the defaults are what `config.json` ships):

| Key | Default | Meaning |
|---|---|---|
| `socket_path` | `null` | `null` resolves to `$XDG_RUNTIME_DIR/assistant/api.sock`, falling back to `/tmp/assistant-<uid>/api.sock` so the path never lives in the shared `/tmp` namespace. `~` is expanded. A relative path stays relative to the working directory. |
| `socket_mode` | `"0600"` | Octal **string** (YAML-style `"0640"` or plain `"640"`), accepted from `0o001` to `0o777`: file modes cannot be written as JSON numbers without ambiguity (`0600` is not valid JSON, `600` would be decimal 600). The file is created under `umask(0o777)` and the resulting mode is verified, so a permissive umask cannot widen it. Values without owner access are accepted but make the socket unusable. |
| `tcp_debug` | `null` | `null` keeps the API on the socket. Setting `{ "host": "127.0.0.1", "port": 8000 }` serves over loopback TCP for debugging only; a non-loopback host raises `ConfigError` (ADR-023). |

There is no port, host or TLS setting for the normal path: the API is reachable by a local process through the socket file only, and anything else is the `tcp_debug` exception.

`rag` keys (validated by the retriever adapter, not by a shared vendor model):

| Key | Default | Meaning |
|---|---|---|
| `retriever` | `"rag"` | Member of `RetrieverName`; `rag` is the only registered implementation (`RETRIEVER_REGISTRY`, ADR-019) and an unknown name fails startup with `ConfigError`. |
| `top_k` | `5` | Chunks requested per recall. `0` is the `health()` probe and is answered locally without an embedding call, so a health check never depends on the embedding server. |
| `provider_config` | — | Handed to `RagRetriever`: `db_provider` (`"sqlite"`), `db_path` (index file, **separate** from `database.path`), `uploads_dir`, `embedding_provider`, `embedding_model` (required), `embedding_url`, `embedding_api_key`, `embedding_dim`. The adapter validates this subset into `RagBackendSettings` when the library stack is first built (first recall or index, not at startup) and raises `ConfigError` instead of crashing with a raw `ValidationError`. |

The index file is deliberately independent of `database.path`: rebuilding embeddings must never touch chat history or persona data (ADR-025). `top_k` also sets the filter over-fetch — the library caps the KNN window at `MAX_KNN_K = 4096` and falls back to an exact filtered scan, so a large or selective request cannot crash retrieval (EC-15).

The vendor endpoint is provider data, not shared configuration: `llm.url` was removed and Ollama's `url` now lives in `llm.provider_config`, next to `timeout_seconds` and `tool_calling`. That way a second adapter adds no field to `LLMSettings` and the shared schema stays free of vendor names (ADR-022).

`llm.options` keys (`GenerationOptions`; the pipeline copies them into every request, A4):

| Key | Default | Meaning |
|---|---|---|
| `temperature` | `0.7` | Sampling temperature forwarded to the provider. |
| `top_p` | `1.0` | Nucleus sampling threshold forwarded to the provider. |
| `max_tokens` | `null` | Upper bound on the **reply** length; `null` leaves the provider default. It is not a context-window limit. Ollama receives it as `num_predict`, DeepSeek as `max_tokens`. |
| `stop` | `[]` | Stop sequences; an empty list sends nothing. |
| `available_expressions` | `{}` | Core-only field; it is never forwarded to a vendor adapter. |

Options that are not modelled (seed, repetition penalties, structured/JSON output, streaming) are not sent. `llm.provider_config.context_window` is capability metadata only. See [PROVIDERS.md](PROVIDERS.md) for the exact payload mapping.

LLM, DB and RAG ship in the default configuration. Disabling RAG explicitly is not supported: `RetrieverName` has a single member, and a failing retriever degrades a chat turn to a warning instead of removing memory from the pipeline (ADR-025). Keep secrets out of committed files and logs; document configuration precedence once file format is selected. Invalid provider names or settings must fail clearly.
