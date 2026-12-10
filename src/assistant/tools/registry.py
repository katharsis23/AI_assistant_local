"""Tool registry and executor.

The executor validates arguments against the tool's own Pydantic model and
converts failures into structured :class:`ToolResult` values (EC-04). It never
raises for tool-level problems.
"""

from __future__ import annotations

from pydantic import ValidationError

from assistant.models import ToolCall, ToolSpec
from assistant.tools.protocol import Tool, ToolResult


class ToolRegistry:
    """Holds tool instances and exposes their specs to the model."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def specs(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name=tool.name,
                description=tool.description,
                parameters_schema=tool.args_model.model_json_schema(),
            )
            for tool in self._tools.values()
        ]


class ToolExecutor:
    """Executes a validated tool call against the registry."""

    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry

    async def execute(self, call: ToolCall) -> ToolResult:
        tool = self._registry.get(call.name)
        if tool is None:
            return ToolResult(ok=False, error=f"Unknown tool {call.name!r}.")
        try:
            args = tool.args_model.model_validate(call.arguments)
        except ValidationError as exc:
            return ToolResult(ok=False, error=f"Invalid arguments: {exc}")
        try:
            return await tool.execute(args)
        except Exception as exc:  # tool failures are data, never crashes
            return ToolResult(ok=False, error=f"{type(exc).__name__}: {exc}")
