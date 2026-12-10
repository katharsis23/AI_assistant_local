"""Markdown writer tool (``TOOLS.md``).

The write is constrained to ``tools.markdown_output_dir``: absolute paths,
traversal and symlink escapes are rejected, as is overwriting an existing file
(EC-05). The result describes what actually happened on disk.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from pydantic import BaseModel, Field

from assistant.tools.api import Tool, ToolContext, ToolResult


class MarkdownWriterArgs(BaseModel):
    filename: str = Field(..., description="File name relative to the output dir.")
    content: str = Field(..., description="Markdown content to write.")


class MarkdownWriterTool(Tool):
    name = "write_markdown"
    description = "Write Markdown content into the configured output directory."
    args_model = MarkdownWriterArgs

    async def execute(self, args: BaseModel, context: ToolContext) -> ToolResult:
        parsed = MarkdownWriterArgs.model_validate(args)
        requested = parsed.filename.strip()
        if not requested:
            return _rejected("the filename must not be empty")
        relative = Path(requested)
        if relative.is_absolute():
            return _rejected("the filename must be relative to the output directory")
        if relative.suffix.lower() != ".md":
            return _rejected("the filename must end with '.md'")

        output_dir = context.settings.tools.markdown_output_dir.resolve()
        target = (output_dir / relative).resolve()
        if not target.is_relative_to(output_dir):
            return _rejected("the filename escapes the configured output directory")
        if target.exists():
            return _rejected(f"{relative.as_posix()!r} already exists")

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(target.write_text, parsed.content, encoding="utf-8")
        except OSError as exc:
            return ToolResult(ok=False, error=f"Cannot write {requested!r}: {exc}")

        return ToolResult(
            ok=True,
            output=f"Wrote {len(parsed.content)} characters to {relative.as_posix()!r}.",
        )


def _rejected(reason: str) -> ToolResult:
    return ToolResult(ok=False, error=f"Cannot write the file: {reason}.")
