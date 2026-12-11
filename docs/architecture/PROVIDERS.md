# Providers and contracts

Accepted: Python Protocols and typed models define replaceable boundaries; concrete adapters translate external APIs. Use SOLID and DI only where useful. No mandatory abstract base class hierarchy or separate package for each adapter.

| Boundary | MVP implementation / direction |
|---|---|
| LLM provider | Ollama (`ollama`) plus DeepSeek (`deepseek`, OpenAI-compatible) |
| Database provider | SQLite only |
| Embedding/vector retrieval | Reuse or adapt existing RAG library |
| Tool | Markdown writer; optional explicit memory operation |

LLM contract must represent structured role-based messages, tool definitions, tool calls and final responses without leaking vendor payloads. Tool capability handling is required; in the MVP `llm.provider_config.tool_calling` declares it and nothing is probed over the network (ADR-022). Non-streaming responses suffice for MVP. Expression selection may be represented in the normalized response or as an internal tool event.

Implemented adapters and the details each one hides:

| Provider | Endpoint | Notes |
|---|---|---|
| `ollama` | `POST {url}/api/chat`, non-streaming | `url`, `timeout_seconds`, `tool_calling`, `context_window` from `llm.provider_config`; no request timeout below 300 s by default because local generation is slow |
| `deepseek` | `POST {url}/chat/completions` | OpenAI-compatible payload; `api_key_env` names the environment variable (EC-09) and the key is a `SecretStr` that never appears in an error message |

Both adapters translate transport failures into the EC-02 types (`ProviderTimeout`, `ProviderUnavailable`, `ProviderError`) and unusable bodies into `InvalidProviderResponse`; neither forwards core-only fields such as `available_expressions` to the vendor. Contract tests use `httpx.MockTransport`, so no server or extra dependency is needed.

Use `typing.Protocol` for behavioral boundaries and Pydantic models for validated data. Provider-specific settings and exceptions should be translated at the boundary. Factories instantiate concrete adapters; controllers consume the resulting contracts. Do not create speculative interfaces for Config, factories or simple helpers.

Contract tests should exercise common behavior and provider-specific integration tests should be separate. Remote requests may transmit retrieved context, persona and history; disclose this to users.
