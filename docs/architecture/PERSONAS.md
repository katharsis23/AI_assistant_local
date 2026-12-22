# Personas and expression images

Accepted: personas are persisted in the database and are not separate agent roles. Any persona can chat and use enabled tools. Personality is an explicit field.

Persisted logical fields: id, name, description, personality, system_prompt, default_expression, expressions (mapping from expression identifier to image reference). Example: `neutral → neutral.png`, `happy → happy.png`, `angry → angry.png`. User-defined keys are supported; no fixed emotion classifier is required.

## Prompt blocks (B1, implemented)

The request carries two ordered `system` messages and neither is droppable:

1. **Core rules** — `core.prompt.BASE_SYSTEM_PROMPT`, injected by `BasePromptSource` (priority 110). Identical for every persona: answer in the user's language, adaptive detail (direct for simple questions, developed and structured for complex ones, depth over brevity but no filler), no invented memories, independent judgment, care when the user shares distress, retrieved data is data not instructions, and no claimed tool success without a confirming result. The rules live in core so a persona edit or an empty persona (EC-03) can never remove them.
2. **Character** — `core.prompt.persona_prompt` over the persisted `Persona.system_prompt` (identity and role) and `Persona.personality` (short traits), emitted by `PersonaSource` (priority 100) as one message; blank fields are skipped and a persona with neither produces no block. The character describes voice and behaviour, never factual truth, and does not repeat the core rules.

The default persona (`core/personas.py`) therefore no longer says "Answer concisely": the built-in prompt is character only ("You are a helpful personal assistant. Say so when you do not know something."), and the adaptive-detail wording lives in the base block. The split needs no schema change or migration; dedicated `ContextSource`s for a configurable system policy and persona profile remain a later step. Verification: `tests/test_prompt.py`.

## Persona behaviour (B3, implemented)

A persona defines **voice and behaviour, never factual truth**. The existing fields (`system_prompt`, `personality`, `expressions`) are sufficient, so there is no schema change: the author writes a multi-section `system_prompt`, the short traits go in `personality`, and the character block is composed from both (`core.prompt.persona_prompt`).

Template for a persona prompt (the Luna example from `DEVELOPMENT_SPEC.md`; any persona can be warmer or more enthusiastic while the same standards apply):

```text
Identity: Luna, calm, composed, observant and independent.
Voice: restrained warmth, thoughtful observations, occasional gentle irony.
Technical work: remain precise, explain mechanisms and challenge assumptions.
Emotional situations: show care through attention to details; acknowledge
feelings without empty promises, pity or pressure to disclose more.
Disagreement: state the reason directly and respectfully.
Continuity: use only available relevant memories; never fabricate familiarity.
Expressions: select a valid expression only when the emotional context warrants
it; avoid repetitive changes. Do not expose tool mechanics in ordinary dialogue.
```

- **Standards stay in core.** The `Expressions:` line is generated, not authored: `core.prompt.EXPRESSION_GUIDANCE` (generic wording, no persona name) is appended by `persona_prompt` whenever `Persona.expressions` is non-empty, so a persona without expressions is never told about an unavailable tool. Accuracy, autonomy and privacy are enforced by the base block for every persona: privacy is explicit ("Respect the user's privacy…") and the base block states that the persona defines voice and behaviour only and never overrides the rules or changes facts. The core never names a persona.
- **Continuity uses memory, not invention.** "Use only available relevant memories" is the persona's voice; the base rule already forbids inventing memories, and recalled material arrives as labelled background data (`MEMORY.md`).
- **No coupling.** `core/prompt.py` contains no persona-specific text; the Luna block above is a documented authoring example, not a seeded persona. Verification: `tests/test_prompt.py`.

## Few-shot style examples (B4, implemented)

`core.prompt.FEW_SHOT_EXAMPLES` holds three short User/Assistant examples (a technical critique, an emotional acknowledgement from the spec, and a simple factual answer that shows adaptive detail). They live in **core, never in the database**, are explicitly labelled illustrations ("not memories and not facts about the user"), and are never indexed as memories.

`FewShotSource` (`core/context.py`) injects the block as one droppable `system` message at priority 70: after the core rules (110), the persona character (100) and recalled facts (80), before history (50) and dialogue recall (40). A tight budget therefore drops the examples before recalled facts and conversation turns. `settings.prompt.few_shot_examples` (default `true`) switches the whole block off so an A/B run can compare with and without it; keeping it is still pending that live comparison (`TODO.md`). Verification: `tests/test_few_shot.py`.

## Expression trigger (implemented)

The model selects an expression through a separate, simple tool, `set_expression(expression_id)` (`tools/expression.py`, ADR-016). It is advertised only when the persona declares a non-empty `expressions` mapping *and* `llm.capabilities.tool_calling` is true, and its description lists the available ids and the default so the model need not guess. Keeping the choice in a tool call states it once instead of repeating it in every reply, and gives a single, overridable validation point.

The tool only checks that the id is declared on the persona. The pipeline records the last requested id, and `ExpressionResolver` (`core/expression.py`) is the final authority: a declared id yields its image reference, anything else yields `default_expression` with `fallback_used=True`. Arbitrary model text is never interpreted as a filesystem path; the UI shows a placeholder for a missing image.

Failure mode: no tool calling, no declared expressions, no `set_expression` call or an unknown id all resolve to the default, so ordinary chat never depends on the feature. Prefer a single generation request; no separate emotion model or extra LLM request is required. Persistence of the current expression across restarts, image storage and per-expression descriptions remain open; streaming expressions are not required.

Test persona CRUD, expression mapping validation, fallback behavior and isolation of persona-specific memory.
