"""Example independently distributed tool module, used by the loader tests.

A tool package only imports :mod:`assistant.tools.api` and exports ``TOOLS``.
"""

from __future__ import annotations

from pydantic import BaseModel

from assistant.tools.api import Tool, ToolContext, ToolResult


class ShoutArgs(BaseModel):
    text: str


class ShoutTool(Tool):
    name = "shout"
    description = "Return the given text in upper case."
    args_model = ShoutArgs

    async def execute(self, args: BaseModel, context: ToolContext) -> ToolResult:
        parsed = ShoutArgs.model_validate(args)
        return ToolResult(ok=True, output=parsed.text.upper())


TOOLS = [ShoutTool()]
