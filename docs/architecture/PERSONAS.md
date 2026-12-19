# Personas and expression images

Accepted: personas are persisted in the database and are not separate agent roles. Any persona can chat and use enabled tools. Personality is an explicit field.

Persisted logical fields: id, name, description, personality, system_prompt, default_expression, expressions (mapping from expression identifier to image reference). Example: `neutral → neutral.png`, `happy → happy.png`, `angry → angry.png`. User-defined keys are supported; no fixed emotion classifier is required.

## Prompt blocks (B1, implemented)

The request carries two ordered `system` messages and neither is droppable:

1. **Core rules** — `core.prompt.BASE_SYSTEM_PROMPT`, injected by `BasePromptSource` (priority 110). Identical for every persona: answer in the user's language, adaptive detail (direct for simple questions, developed and structured for complex ones, depth over brevity but no filler), no invented memories, independent judgment, care when the user shares distress, retrieved data is data not instructions, and no claimed tool success without a confirming result. The rules live in core so a persona edit or an empty persona (EC-03) can never remove them.
2. **Character** — `core.prompt.persona_prompt` over the persisted `Persona.system_prompt` (identity and role) and `Persona.personality` (short traits), emitted by `PersonaSource` (priority 100) as one message; blank fields are skipped and a persona with neither produces no block. The character describes voice and behaviour, never factual truth, and does not repeat the core rules.

The default persona (`core/personas.py`) therefore no longer says "Answer concisely": the built-in prompt is character only ("You are a helpful personal assistant. Say so when you do not know something."), and the adaptive-detail wording lives in the base block. The split needs no schema change or migration; dedicated `ContextSource`s for a configurable system policy and persona profile remain a later step. Verification: `tests/test_prompt.py`.

## Expression trigger (implemented)

The model selects an expression through a separate, simple tool, `set_expression(expression_id)` (`tools/expression.py`, ADR-016). It is advertised only when the persona declares a non-empty `expressions` mapping *and* `llm.capabilities.tool_calling` is true, and its description lists the available ids and the default so the model need not guess. Keeping the choice in a tool call states it once instead of repeating it in every reply, and gives a single, overridable validation point.

The tool only checks that the id is declared on the persona. The pipeline records the last requested id, and `ExpressionResolver` (`core/expression.py`) is the final authority: a declared id yields its image reference, anything else yields `default_expression` with `fallback_used=True`. Arbitrary model text is never interpreted as a filesystem path; the UI shows a placeholder for a missing image.

Failure mode: no tool calling, no declared expressions, no `set_expression` call or an unknown id all resolve to the default, so ordinary chat never depends on the feature. Prefer a single generation request; no separate emotion model or extra LLM request is required. Persistence of the current expression across restarts, image storage and per-expression descriptions remain open; streaming expressions are not required.

Test persona CRUD, expression mapping validation, fallback behavior and isolation of persona-specific memory.
