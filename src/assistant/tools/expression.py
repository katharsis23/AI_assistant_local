"""Internal ``set_expression`` tool (``PERSONAS.md``, ADR-016).

The pipeline builds this tool per turn from the active persona, so it is not a
module-level ``TOOLS`` export and never reaches the tool loader or
:class:`~assistant.tools.registry.ToolRegistry`. Validation is a single existence
check -- the id must be declared on the persona -- while
:class:`~assistant.core.expression.ExpressionResolver` stays the final authority:
anything unknown falls back to ``default_expression`` and never becomes a path
(EC-12).
"""

from __future__ import annotations

from pydantic import BaseModel

from assistant.models import Persona
from assistant.tools.api import Tool, ToolContext, ToolResult

#: Name of the internal tool the model calls to choose an expression.
SET_EXPRESSION_TOOL = "set_expression"


class SetExpressionArgs(BaseModel):
    """Arguments for the ``set_expression`` tool."""

    expression_id: str


class SetExpressionTool(Tool):
    """Lets the model choose one of the persona's declared expressions.

    Keeping the choice in a tool call (rather than repeating it in every reply)
    states it once and gives a single, overridable validation point. The tool
    description lists the available ids so the model need not guess.
    """

    name = SET_EXPRESSION_TOOL
    args_model = SetExpressionArgs
    description: str

    def __init__(self, persona: Persona) -> None:
        self._expressions = persona.expressions
        available = ", ".join(sorted(persona.expressions))
        self.description = (
            "Choose the expression to display for this reply. "
            f"Available expressions: {available}. "
            f"Default: {persona.default_expression}. "
            "Call this only when you want to change the expression."
        )

    async def execute(self, args: BaseModel, context: ToolContext) -> ToolResult:
        parsed = SetExpressionArgs.model_validate(args)
        if parsed.expression_id not in self._expressions:
            available = ", ".join(sorted(self._expressions))
            return ToolResult(
                ok=False,
                error=(
                    f"Unknown expression {parsed.expression_id!r}. "
                    f"Available: {available}."
                ),
            )
        return ToolResult(
            ok=True, output=f"Expression set to {parsed.expression_id!r}."
        )
