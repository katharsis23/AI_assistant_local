"""Markdown writer tool (skeleton).

TODO(CLASS_DIAGRAM §12 step 5): constrain writes to
``tools.markdown_output_dir`` and reject path traversal / symlink escapes
(EC-05). A tool result must describe the actual outcome, not the intent.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from assistant.config.settings import Settings
from assistant.tools.protocol import Tool, ToolResult


class MarkdownWriterArgs(BaseModel):
    filename: str = Field(..., description="File name relative to the output dir.")
    content: str = Field(..., description="Markdown content to write.")


class MarkdownWriterTool(Tool):
    name = "write_markdown"
    description = "Write Markdown content into the configured output directory."
    args_model = MarkdownWriterArgs

    def __init__(self, settings: Settings) -> None:
        self._output_dir: Path = settings.tools.markdown_output_dir

    async def execute(self, args: BaseModel) -> ToolResult:
        raise NotImplementedError(
            "MarkdownWriterTool.execute is pending (CLASS_DIAGRAM §12 step 5)."
        )
