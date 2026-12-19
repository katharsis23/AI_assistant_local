# Personas and expression images

Accepted: personas are persisted in the database and are not separate agent roles. Any persona can chat and use enabled tools. Personality is an explicit field.

Persisted logical fields: id, name, description, personality, system_prompt, default_expression, expressions (mapping from expression identifier to image reference). Example: `neutral → neutral.png`, `happy → happy.png`, `angry → angry.png`. User-defined keys are supported; no fixed emotion classifier is required.

## Expression trigger (implemented)

The model selects an expression through a separate, simple tool, `set_expression(expression_id)` (`tools/expression.py`, ADR-016). It is advertised only when the persona declares a non-empty `expressions` mapping *and* `llm.capabilities.tool_calling` is true, and its description lists the available ids and the default so the model need not guess. Keeping the choice in a tool call states it once instead of repeating it in every reply, and gives a single, overridable validation point.

The tool only checks that the id is declared on the persona. The pipeline records the last requested id, and `ExpressionResolver` (`core/expression.py`) is the final authority: a declared id yields its image reference, anything else yields `default_expression` with `fallback_used=True`. Arbitrary model text is never interpreted as a filesystem path; the UI shows a placeholder for a missing image.

Failure mode: no tool calling, no declared expressions, no `set_expression` call or an unknown id all resolve to the default, so ordinary chat never depends on the feature. Prefer a single generation request; no separate emotion model or extra LLM request is required. Persistence of the current expression across restarts, image storage and per-expression descriptions remain open; streaming expressions are not required.

Test persona CRUD, expression mapping validation, fallback behavior and isolation of persona-specific memory.
