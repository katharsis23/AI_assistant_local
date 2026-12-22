# Providers and contracts

Accepted: Python Protocols and typed models define replaceable boundaries; concrete adapters translate external APIs. Use SOLID and DI only where useful. No mandatory abstract base class hierarchy or separate package for each adapter.

| Boundary | MVP implementation / direction |
|---|---|
| LLM provider | Ollama (`ollama`), DeepSeek (`deepseek`, OpenAI-compatible), Gemini (`gemini`, Google GenAI Interactions API) and llama.cpp (`llama_cpp`, local OpenAI-compatible server) |
| Database provider | SQLite only |
| Embedding/vector retrieval | Reuse or adapt existing RAG library |
| Tool | Markdown writer; optional explicit memory operation |

LLM contract must represent structured role-based messages, tool definitions, tool calls and final responses without leaking vendor payloads. Tool capability handling is required; in the MVP `llm.provider_config.tool_calling` declares it and nothing is probed over the network (ADR-022). Non-streaming responses suffice for MVP. Expression selection may be represented in the normalized response or as an internal tool event.

Implemented adapters and the details each one hides:

| Provider | Endpoint | Notes |
|---|---|---|
| `ollama` | `POST {url}/api/chat`, non-streaming | `url`, `timeout_seconds`, `tool_calling`, `context_window` from `llm.provider_config`; no request timeout below 300 s by default because local generation is slow |
| `deepseek` | `POST {url}/chat/completions` | OpenAI-compatible payload; `api_key_env` names the environment variable (EC-09) and the key is a `SecretStr` that never appears in an error message |
| `gemini` | `POST {base_url}/{api_version}/interactions`, non-streaming | Google GenAI SDK (`google-genai`, Interactions API); `base_url`, `api_version`, `timeout_seconds`, `retry_attempts`, `store`, `automatic_continuation`, `api_key_env`, `tool_calling`, `context_window` from `llm.provider_config`; system prompts become `system_instruction`, tool calls and results become `function_call` / `function_result` steps, tools become flat `{"type": "function", ...}` declarations; stateless by default (`store=false`); the key is a `SecretStr` sent as `x-goog-api-key` and never logged |
| `llama_cpp` | `POST {url}/v1/chat/completions`, non-streaming | Local `llama-server` (OpenAI-compatible route); `url`, `timeout_seconds`, `tool_calling`, `context_window` from `llm.provider_config`; no API key; OpenAI `tools` shape (the server needs `--jinja` for a tool-capable chat template); accepts both the OpenAI and the documented flat llama.cpp tool-call shapes (`finish_reason: "tool"` is normalised to `tool_calls`); `--ctx-size`/`--threads`/`--batch-size` stay on the server command line; a non-2xx reply surfaces the server's `error.message` (e.g. `model 'loyal-6b' not found`, `exceeded_context_size`) inside the `ProviderError` |

All four adapters translate transport failures into the EC-02 types (`ProviderTimeout`, `ProviderUnavailable`, `ProviderError`) and unusable bodies into `InvalidProviderResponse`; none forwards core-only fields such as `available_expressions` to the vendor. Contract tests use `httpx.MockTransport`, so no server or extra dependency is needed; the Gemini adapter injects it as `http_options.httpx_async_client`.

**System messages.** The neutral contract keeps several `system` blocks on purpose (B1 core rules plus persona character, B4 few-shot examples, recalled background data; `DialogueMemorySource`, priority 40, can even follow history), and each adapter normalises them to what its endpoint accepts. Gemini carries the leading blocks in `system_instruction` and a later block as a `system_input` step. `llama_cpp` folds every `system` block, in source order and joined by a blank line, into one leading `system` message: `llama-server --jinja` renders the model's own Jinja chat template, and strict templates (Qwen3-style, for one) raise `System message must be at the beginning.` — an HTTP 500 for the whole turn — for any `system` message that is not the first one, while every chat-template family accepts a single leading `system` message. The fold preserves content order, drops blank blocks, leaves the ordinary one-leading-block request unchanged, and keeps tool calls and tool results in place. This is template-independent: no model name, configuration key or `GET /props` probe is involved, so the same payload works for Llama, Mistral, Qwen or Gemma GGUFs. Ollama and DeepSeek forward the messages unchanged; the constraint was observed on `llama-server`.

**Generation options (A4, B2).** `ChatPipeline` attaches a deep copy of `settings.llm.options` to the first `LLMRequest` of every turn (`GenerationOptions`), so tool-loop calls derived from that request keep the same effective values and `Settings` is never mutated. The copy is capped by `core.parameters.effective_options`: an unset `max_tokens` takes `context.reserved_output_tokens` and a larger configured value is lowered to it, so every request carries a concrete answer cap aligned with the reserve. Every field is forwarded explicitly by each adapter:

| `GenerationOptions` | Default | Ollama payload | DeepSeek payload | Gemini payload | llama.cpp payload |
|---|---|---|---|---|---|
| `temperature` | `0.7` | `options.temperature` | `temperature` | `generation_config.temperature` | `temperature` |
| `top_p` | `1.0` | `options.top_p` | `top_p` | `generation_config.top_p` | `top_p` |
| `max_tokens` | `null` → reserve | `options.num_predict` | `max_tokens` | `generation_config.max_output_tokens` | `max_tokens` |
| `stop` | `[]` | `options.stop` (omitted when empty) | `stop` (omitted when empty) | `generation_config.stop_sequences` (omitted when empty) | `stop` (omitted when empty) |
| `available_expressions` | `{}` | never sent (core concern) | never sent (core concern) | never sent (core concern) | never sent (core concern) |

`max_tokens` caps the **generated reply** only; it is not a context limit. The prompt budget comes from the effective `context_budget_tokens` (itself capped by a declared `context_window`) minus `context.reserved_output_tokens` (`MEMORY.md`, A3). `llm.provider_config.context_window` is capability metadata reported by `capabilities.context_window`, used to cap the budget and shown in `GET /diagnostics`, and is never sent to the vendor (`num_ctx` is not set). Unsupported options are simply absent from `GenerationOptions`: there is no `seed`, repetition penalty or JSON/structured-output mode request (`structured_output` capability is `false`), and streaming is deferred (ADR-013). Contract tests assert the exact payloads, the defaults and the `available_expressions` exclusion for every adapter; a direct `LLMRequest` can still construct `max_tokens=None` and the adapters then omit the field.

Use `typing.Protocol` for behavioral boundaries and Pydantic models for validated data. Provider-specific settings and exceptions should be translated at the boundary. Factories instantiate concrete adapters; controllers consume the resulting contracts. Do not create speculative interfaces for Config, factories or simple helpers.

Contract tests should exercise common behavior and provider-specific integration tests should be separate. Remote requests may transmit retrieved context, persona and history; disclose this to users.
