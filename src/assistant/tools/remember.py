"""Explicit remember-fact tool (skeleton).

TODO(CLASS_DIAGRAM §12 step 5): persist the fact and index it through
:class:`~assistant.memory.service.MemoryService`.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from assistant.memory.service import MemoryService
from assistant.tools.protocol import Tool, ToolResult


class RememberFactArgs(BaseModel):
    text: str = Field(..., description="Fact to remember.")
    persona_id: str | None = Field(default=None, description="Optional persona scope.")


class RememberFactTool(Tool):
    name = "remember_fact"
    description = "Store an explicit fact in long-term memory."
    args_model = RememberFactArgs

    def __init__(self, memory: MemoryService) -> None:
        self._memory = memory

    async def execute(self, args: BaseModel) -> ToolResult:
        raise NotImplementedError(
            "RememberFactTool.execute is pending (CLASS_DIAGRAM §12 step 5)."
        )
