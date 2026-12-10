# TODO

Unchecked items are planned, not implementation claims.

## Foundation
- [ ] Review architecture decisions and confirm proposed memory/tool policies.
- [ ] Audit reusable RAG, notes, FastAPI and QML code and licenses.
- [x] Initialize Poetry, verify the Nix shell and test tooling (pytest/ruff/mypy).
- [ ] Select license (ADR-005).
- [x] Implement settings (JSON config), provider contracts and the async facade skeleton.
- [x] Replace the generic `Registry[T]` with enum-keyed registries (`LLM_REGISTRY`, `DATABASE_REGISTRY`, `RETRIEVER_REGISTRY`) and `create_*` lookups (ADR-019).
- [x] Make the token estimator English-focused (whitespace-normalised `ceil(chars / 4)`).
- [ ] Calibrate the token estimator against the configured model's tokenizer; count tool schemas in the budget.
- [ ] Add `TOOLS_REGISTRY` with a `ToolContext` (settings + memory) once the tool loop exists; validate `tools.enabled` and warn on unknown tool names.
- [ ] Implement concrete providers (Ollama, remote LLM, SQLite, RAG adapter) and the tool loop.
- [ ] Move the default config file to `$XDG_CONFIG_HOME/assistant/config.json` (see `settings.py` note).
- [ ] Extend the pre-commit hook with ruff, mypy and pytest (it currently checks whitespace only).

## MVP vertical slices
- [ ] Transport-independent async facade with Ollama; add one remote adapter.
- [ ] SQLite provider, factory and controller; chat/persona persistence.
- [ ] Adapt RAG retrieval and text ingestion; implement context and memory.
- [ ] Persona personality and expression mapping/trigger.
- [ ] Bounded tool calling and Markdown writer.
- [ ] Thin FastAPI adapter and QML client; memory inspection/deletion.
- [ ] Model/prompt experiments, Linux/NixOS verification and AI usage documentation.

## Deferred
Streaming, Faster Whisper, centralized permissions, sandboxing, hot reload, distributed execution, advanced agents, Windows/macOS testing. Memory editing is desirable if time permits.
