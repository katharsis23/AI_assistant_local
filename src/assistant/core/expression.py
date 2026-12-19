"""Expression resolution with a safe fallback (``PERSONAS.md``, EC-12).

The model picks an expression through the ``set_expression`` tool in
:mod:`assistant.tools.expression`; :class:`ExpressionResolver` is the final
authority: anything unknown falls back to ``default_expression`` and never
becomes a path (ADR-016).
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
