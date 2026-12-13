"""Tool registry and executor.

The registry holds tool instances and rejects duplicate names at startup. The
executor validates arguments against the tool's own Pydantic model, passes the
turn's :class:`ToolContext` and converts failures into structured
:class:`ToolResult` values (EC-04). It never raises for tool-level problems.
"""

from __future__ import annotations

from collections.abc import Iterable
from time import perf_counter

from pydantic import ValidationError

from assistant.errors import ConfigError
from assistant.logging import get_logger, preview
from assistant.models import ToolCall, ToolSpec
from assistant.tools.api import Tool, ToolContext, ToolResult

logger = get_logger("tools")


class ToolRegistry:
    """Holds tool instances and exposes their specs to the model."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        """Add a tool; a duplicate name is a configuration error."""
        if tool.name in self._tools:
            raise ConfigError(
                f"Duplicate tool name {tool.name!r}.", code="duplicate_tool"
            )
        self._tools[tool.name] = tool

    def register_all(self, tools: Iterable[Tool]) -> None:
        for tool in tools:
            self.register(tool)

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

    async def execute(self, call: ToolCall, context: ToolContext) -> ToolResult:
        tool = self._registry.get(call.name)
        if tool is None:
            logger.warning("unknown tool requested name=%s", call.name)
            return ToolResult(ok=False, error=f"Unknown tool {call.name!r}.")
        return await self.execute_tool(tool, call, context)

    async def execute_tool(
        self, tool: Tool, call: ToolCall, context: ToolContext
    ) -> ToolResult:
        """Validate and run one call against a specific tool instance."""
        try:
            args = tool.args_model.model_validate(call.arguments)
        except ValidationError as exc:
            logger.warning("tool=%s invalid arguments", tool.name)
            logger.debug("tool=%s argument error: %s", tool.name, preview(exc))
            return ToolResult(ok=False, error=f"Invalid arguments: {exc}")
        started = perf_counter()
        try:
            result = await tool.execute(args, context)
        except Exception as exc:  # tool failures are data, never crashes
            logger.exception("tool=%s raised", tool.name)
            return ToolResult(ok=False, error=f"{type(exc).__name__}: {exc}")
        elapsed = (perf_counter() - started) * 1000
        if result.ok:
            logger.info("tool=%s ok duration_ms=%.0f", tool.name, elapsed)
            logger.debug("tool=%s output: %s", tool.name, preview(result.output or ""))
        else:
            logger.warning("tool=%s failed duration_ms=%.0f", tool.name, elapsed)
            logger.debug("tool=%s error: %s", tool.name, preview(result.error or ""))
        return result
