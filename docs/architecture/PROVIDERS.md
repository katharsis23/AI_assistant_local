# Providers and contracts

Accepted: Python Protocols and typed models define replaceable boundaries; concrete adapters translate external APIs. Use SOLID and DI only where useful. No mandatory abstract base class hierarchy or separate package for each adapter.

| Boundary | MVP implementation / direction |
|---|---|
| LLM provider | Ollama plus one remote adapter |
| Database provider | SQLite only |
| Embedding/vector retrieval | Reuse or adapt existing RAG library |
| Tool | Markdown writer; optional explicit memory operation |

LLM contract must represent structured role-based messages, tool definitions, tool calls and final responses without leaking vendor payloads. Tool capability handling is required; exact detection/configuration is open. Non-streaming responses suffice for MVP. Expression selection may be represented in the normalized response or as an internal tool event.

Use `typing.Protocol` for behavioral boundaries and Pydantic models for validated data. Provider-specific settings and exceptions should be translated at the boundary. Factories instantiate concrete adapters; controllers consume the resulting contracts. Do not create speculative interfaces for Config, factories or simple helpers.

Contract tests should exercise common behavior and provider-specific integration tests should be separate. Remote requests may transmit retrieved context, persona and history; disclose this to users.
