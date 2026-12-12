# Tools and agent behavior

Accepted: one assistant pipeline, no separate persona roles; Markdown writer is an MVP demonstration. Faster Whisper is deferred. Central permission policy and sandbox are outside MVP.

## Unified tool API (`src/assistant/tools/api.py`)

Every tool — built-in or third-party — implements the same contract and imports only this module:

- `name`: lower_snake_case, unique across all loaded tools.
- `description`: shown to the model, must say what the tool does.
- `args_model`: a Pydantic `BaseModel` used both for the provider schema and for validation.
- `async execute(args, context) -> ToolResult` where `context: ToolContext` carries what the tool may use.

`ToolContext` is built by the core for each chat turn and passed to every call: `settings`, `persona_id` and narrow capabilities (currently `remember(text, persona_id)`). A tool never receives the database, the memory service or the LLM; adding a capability means adding one attribute to the context and one binding in `Assistant._tool_context`. Tools are therefore stateless to construct: `ToolFactory = Callable[[], Tool]`.

`ToolResult` reports the factual outcome: `ok`, optional `output`, optional `error`, optional `data`. Failures are data, not exceptions (EC-04) — invalid arguments, unknown tools, rejected writes and provider errors all become failed results plus a warning, never a crashed turn.

## Distribution

Tools are distributed as independent modules:

- a package exports `TOOLS: Sequence[Tool]` and imports only `assistant.tools.api` (no core imports, no side-effecting registration);
- it is enabled by adding its import path to `tools.modules` in configuration (for example `"modules": ["my_pkg.assistant_tools"]`);
- the built-in tools are listed by name in `tools.enabled` and resolved through `TOOLS_REGISTRY` in `src/assistant/bootstrap.py`;
- `assistant/tools/loader.py` (`build_tools`, `load_tools`, `validate_tool`) imports the configured modules, validates every tool and raises `ConfigError` for unimportable modules, a missing `TOOLS` export, or a malformed tool (EC-01).

Import paths are explicit configuration, not directory scanning or entry-point discovery: nothing is imported or executed without being named in the config. Duplicate tool names are rejected by `ToolRegistry.register`, so a module cannot shadow a built-in silently.

## Core wiring

The model selects tools through provider tool calling. The pipeline (`core/pipeline.py`) advertises specs only when `llm.capabilities.tool_calling` is true, executes each requested call through `ToolExecutor` (per-turn tools such as `set_expression` go through `ToolExecutor.execute_tool`), appends the assistant tool-call message and one `Role.tool` message per call to the history (with `tool_call_id`), then asks the model again. The loop is bounded by `tools.max_iterations`; when the bound is reached the turn ends with a warning and a message that states the limit was hit. Every call produces a `ToolEvent` (`tool_name`, `ok`, `summary`) in `ChatResult`.

No arbitrary shell execution in MVP.

## Built-in tools

- `write_markdown` (`tools/markdown_writer.py`): writes Markdown under `tools.markdown_output_dir`. Absolute paths, traversal and symlink escapes are rejected, the extension must be `.md`, and an existing file is never overwritten. The result reports the characters actually written.
- `remember_fact` (`tools/remember.py`): stores an explicit fact in the current persona's long-term memory through `ToolContext.remember`; the core persists and indexes it, so the tool has no storage knowledge.
- `set_expression` (`tools/expression.py`): **internal and per-turn**, not a module-loaded built-in. The pipeline builds it from the active persona, advertises it only when the persona declares expressions and the provider supports tool calling, and routes its calls through `ToolExecutor.execute_tool`; `ExpressionResolver` remains the final authority (ADR-016).

## Trust model

Third-party tools are trusted code running with process permissions. Users are responsible for selecting trusted extensions; authors remain responsible for their own implementation. This is a trust model, not a legal liability guarantee or sandbox. Tool output is untrusted data for the model, never an instruction (EC-13).

## Testing

Covered by `tests/test_tool_loader.py` (module loading, validation, unknown/duplicate names), `tests/test_tools.py` (Markdown guards and persona-scoped remembering) and `tests/test_tool_loop.py` (execution, history shape, capability gating, loop limit, unknown tool): invalid arguments, unknown tools, execution failures and loop limits are the required cases.
