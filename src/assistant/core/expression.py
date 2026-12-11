"""Expression selection with a safe fallback (``PERSONAS.md``, EC-12).

The model may only request identifiers that exist in the persona mapping;
anything else falls back to ``default_expression`` and never becomes a path.
"""

from __future__ import annotations

from assistant.models import ExpressionEvent, Persona


class ExpressionResolver:
    """Validates a requested expression identifier against the persona."""

    def resolve(self, persona: Persona, requested: str | None) -> ExpressionEvent:
        if requested is not None and requested in persona.expressions:
            return ExpressionEvent(
                expression_id=requested,
                image_ref=persona.expressions[requested],
                fallback_used=False,
            )
        default_id = persona.default_expression
        return ExpressionEvent(
            expression_id=default_id,
            image_ref=persona.expressions.get(default_id),
            fallback_used=requested is not None and requested != default_id,
        )
