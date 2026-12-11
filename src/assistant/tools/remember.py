"""Explicit remember-fact tool (``TOOLS.md``).

The tool reaches memory only through :class:`~assistant.tools.api.ToolContext`,
which scopes the fact to the persona of the current chat turn. Persisting the
fact is the core's job, so the tool stays independent of storage details.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from assistant.tools.api import Tool, ToolContext, ToolResult


class RememberFactArgs(BaseModel):
    text: str = Field(..., min_length=1, description="Fact to remember.")


class RememberFactTool(Tool):
    name = "remember_fact"
    description = "Store an explicit fact in the current persona's long-term memory."
    args_model = RememberFactArgs

    async def execute(self, args: BaseModel, context: ToolContext) -> ToolResult:
        parsed = RememberFactArgs.model_validate(args)
        text = parsed.text.strip()
        if not text:
            return ToolResult(ok=False, error="The fact text must not be blank.")

        entry = await context.remember(text, context.persona_id)
        return ToolResult(ok=True, output=f"Remembered fact {entry.id}: {entry.text}")
