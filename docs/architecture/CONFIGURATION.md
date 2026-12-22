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

`llm.provider_config` for the `gemini` adapter (validated by `GeminiConfig`; the client keys are injected into `google.genai.Client(http_options=...)`):

| Key | Default | Meaning |
|---|---|---|
| `api_key_env` | `"GEMINI_API_KEY"` | Environment variable read when `llm.api_key` is unset (EC-09); the key is sent as `x-goog-api-key` and never logged. |
| `base_url` | `null` (SDK default) | Custom endpoint; injected as `http_options.base_url`. |
| `api_version` | `null` (SDK default) | Version segment of the request path (`/{api_version}/interactions`); injected as `http_options.api_version`. |
| `timeout_seconds` | `300.0` | Request timeout in seconds (`> 0`); injected as `http_options.timeout` in milliseconds. |
| `retry_attempts` | `null` (SDK default) | Total attempts including the first one (`>= 1`); injected as `http_options.retry_options.attempts`; `1` disables retries. |
| `store` | `false` | Keep the interaction server-side (`store`); off by default so history stays local (EC-09). |
| `automatic_continuation` | `true` | Let the SDK resume a long decode across continuation hops. |
| `tool_calling` | `true` | Declared capability; nothing is probed over the network (ADR-022). |
| `context_window` | `null` | Declared capability; caps the effective context budget and is never sent to the vendor. |

Example `llm` block for Gemini (the key itself stays out of the file, EC-09):

```json
"llm": {
  "provider": "gemini",
  "model": "gemini-4-hydrogen",
  "api_key": null,
  "provider_config": {
    "api_key_env": "GEMINI_API_KEY",
    "timeout_seconds": 300,
    "retry_attempts": 3,
    "store": false,
    "tool_calling": true,
    "context_window": 1048576
  }
}
```

`llm.provider_config` for the `llama_cpp` adapter (validated by `LlamaCppConfig`; no API key, the server is local):

| Key | Default | Meaning |
|---|---|---|
| `url` | `"http://localhost:11435"` | Base URL of a running `llama-server`; requests go to `{url}/v1/chat/completions` (start the server on the same port, e.g. `llama-server --port 11435`). |
| `timeout_seconds` | `300.0` | HTTP client timeout in seconds (`> 0`). |
| `tool_calling` | `true` | Declared capability; `llama-server` only enables tool calling with `--jinja` (set `false` when it runs without it). |
| `context_window` | `null` | Declared capability; caps the effective context budget and is never sent to the vendor. `--ctx-size` is a server startup flag, not a request value. |

Server-side launch options (`--ctx-size`, `--threads`, `--batch-size`) and sampling defaults belong to the `llama-server` command line; per-request sampling comes from `llm.options` (B2), so a `provider_config` key such as `top_k` is ignored rather than sent. `llm.model` must match the id the server advertises (`GET {url}/v1/models`, which follows `--alias` in router mode or `--model`'s file name otherwise); a mismatch is a 400 whose `error.message` (`model 'loyal-6b' not found`) is included in the raised `ProviderError`. Set `context_window` to the server's `--ctx-size` when it is small: it caps the effective context budget, so a request the server would reject with `exceeded_context_size` is avoided client-side. Reasoning models may return a `reasoning_content` field; the adapter reads only `content` and `tool_calls`. The adapter folds the core's several `system` blocks into one leading `system` message, so a strict chat template (Qwen3-style, `System message must be at the beginning.`) never turns a turn into an HTTP 500 whichever GGUF is loaded; there is no `provider_config` key for it (see [PROVIDERS.md](PROVIDERS.md)).

`llm.options` keys (`GenerationOptions`, validated by Pydantic at load time, B2; the pipeline copies the effective values into every request, A4):

| Key | Default | Bounds | Meaning |
|---|---|---|---|
| `temperature` | `0.7` | `0.0`–`2.0` | Sampling temperature forwarded to the provider. The initial experiment uses `0.4`–`0.7` for analytical work and `0.7`–`0.9` for conversational replies; change one sampling parameter at a time when comparing. |
| `top_p` | `1.0` | `0.0`–`1.0` | Nucleus sampling threshold forwarded to the provider. |
| `max_tokens` | `null` | `>= 1` | Upper bound on the **reply** length; `null` means "use `context.reserved_output_tokens`". The effective value is always `min(max_tokens, reserved_output_tokens)`, so the answer cap and the context budget stay aligned. It is not a context-window limit. Ollama receives it as `num_predict`, DeepSeek as `max_tokens`, Gemini as `generation_config.max_output_tokens`. |
| `stop` | `[]` | — | Stop sequences; an empty list sends nothing. |
| `available_expressions` | `{}` | — | Core-only field; it is never forwarded to a vendor adapter. |

Options that are not modelled (seed, repetition penalties, structured/JSON output, streaming) are not sent. `llm.provider_config.context_window` is capability metadata: it is never sent to a vendor, and when declared it caps the effective context budget (`core.parameters.effective_budget`). See [PROVIDERS.md](PROVIDERS.md) for the exact payload mapping.

`context` keys (B2):

| Key | Default | Meaning |
|---|---|---|
| `history_limit` | `20` | Stored messages considered as recent history (`>= 0`). |
| `context_budget_tokens` | `8192` | Prompt window before the reserve; capped by a declared provider `context_window` (`>= 1`). |
| `reserved_output_tokens` | `2048` | Room reserved for the answer (`>= 1`). Must be smaller than `context_budget_tokens`, and the effective `max_tokens` defaults to it. A declared provider window that leaves no room after the reserve fails composition with `ConfigError`. |

`prompt` keys (B4):

| Key | Default | Meaning |
|---|---|---|
| `few_shot_examples` | `true` | Sends the core few-shot style examples block (`core.prompt.FEW_SHOT_EXAMPLES`). Set to `false` to A/B compare against no examples; the examples are never stored in the database. |

**Diagnostics.** `Assistant.diagnostics()` (and `GET /diagnostics`, plus the Python and Tauri clients) reports the effective configuration: provider and model, `api_key_configured` (the key itself is never serialised and `provider_config` is omitted), declared capabilities, the effective `options` with the capped `max_tokens` (`max_output_tokens`), the effective `context_budget_tokens`/`reserved_output_tokens`/`room_tokens`, history limit, database provider, retriever, `rag_top_k` and the few-shot switch.

LLM, DB and RAG ship in the default configuration. Disabling RAG explicitly is not supported: `RetrieverName` has a single member, and a failing retriever degrades a chat turn to a warning instead of removing memory from the pipeline (ADR-025). Keep secrets out of committed files and logs; document configuration precedence once file format is selected. Invalid provider names or settings must fail clearly.
