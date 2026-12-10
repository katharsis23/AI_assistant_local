"""Tool contract and structured result (``CLASS_DIAGRAM.md`` §5).

Tool failures are data, not exceptions: :class:`ToolResult` reports ``ok`` and
an optional ``error`` (EC-04).
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel


class ToolResult(BaseModel):
    ok: bool
    output: str = ""
    error: str | None = None


@runtime_checkable
class Tool(Protocol):
    """Replaceable tool boundary; validated by :class:`ToolExecutor`."""

    name: str
    description: str
    args_model: type[BaseModel]

    async def execute(self, args: BaseModel) -> ToolResult: ...
