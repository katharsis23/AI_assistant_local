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
- `transport` (planned, not implemented): the Unix socket path and its permissions for the FastAPI/uvicorn server (ADR-023). No TCP port is configured by default.

The vendor endpoint is provider data, not shared configuration: `llm.url` was removed and Ollama's `url` now lives in `llm.provider_config`, next to `timeout_seconds` and `tool_calling`. That way a second adapter adds no field to `LLMSettings` and the shared schema stays free of vendor names (ADR-022).

LLM, DB and RAG ship in the default configuration. Whether explicitly disabling RAG is supported remains open. Keep secrets out of committed files and logs; document configuration precedence once file format is selected. Invalid provider names or settings must fail clearly.
