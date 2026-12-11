# Personas and expression images

Accepted: personas are persisted in the database and are not separate agent roles. Any persona can chat and use enabled tools. Personality is an explicit field.

Proposed logical fields: id, name, description, personality, system_prompt, default_expression, expressions (mapping from expression identifier to image reference). Example: `neutral → neutral.png`, `happy → happy.png`, `angry → angry.png`. User-defined keys are supported in principle; no fixed emotion classifier is required.

## Expression trigger (proposed)
Expose available expression identifiers to the model and let it select an identifier in a structured response or internal tool call. The pipeline validates the identifier against the current persona's mapping and emits an expression event/result. The UI changes the image only on a valid selection. Missing/invalid selections should keep the current image or fall back to the default; missing files should show a placeholder. Never interpret arbitrary model text as a filesystem path.

Prefer a single generation request; no separate emotion model or extra LLM request is required by design. Structured output/tool support varies by model, so ordinary chat must still work if expression selection is unavailable. Exact trigger format, persistence of current expression and image storage are open. Streaming expressions are not required.

Test persona CRUD, expression mapping validation, fallback behavior and isolation of persona-specific memory.
