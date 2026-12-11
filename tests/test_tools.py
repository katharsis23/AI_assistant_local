"""Built-in tools: Markdown output guards (EC-05) and persona-scoped memory."""

from __future__ import annotations

from pathlib import Path

from assistant.config.settings import load_settings
from assistant.models import ToolCall
from assistant.tools.api import Tool
from assistant.tools.markdown_writer import MarkdownWriterTool
from assistant.tools.registry import ToolExecutor, ToolRegistry
from assistant.tools.remember import RememberFactTool
from tests.fakes import make_tool_context


def _executor(tool: Tool) -> ToolExecutor:
    registry = ToolRegistry()
    registry.register(tool)
    return ToolExecutor(registry)


async def test_markdown_is_written_inside_the_output_directory(tmp_path: Path) -> None:
    settings = load_settings(tools={"markdown_output_dir": str(tmp_path / "notes")})
    executor = _executor(MarkdownWriterTool())

    result = await executor.execute(
        ToolCall(
            id="c1",
            name="write_markdown",
            arguments={"filename": "daily/note.md", "content": "# Hello"},
        ),
        make_tool_context(settings=settings),
    )

    written = tmp_path / "notes" / "daily" / "note.md"
    assert result.ok, result.error
    assert written.read_text(encoding="utf-8") == "# Hello"
    assert "daily/note.md" in result.output


async def test_traversal_outside_the_output_directory_is_rejected(
    tmp_path: Path,
) -> None:
    settings = load_settings(tools={"markdown_output_dir": str(tmp_path / "notes")})

    result = await _executor(MarkdownWriterTool()).execute(
        ToolCall(
            id="c1",
            name="write_markdown",
            arguments={"filename": "../escape.md", "content": "# nope"},
        ),
        make_tool_context(settings=settings),
    )

    assert result.ok is False
    assert "escapes" in (result.error or "")
    assert not (tmp_path / "escape.md").exists()


async def test_symlink_escape_is_rejected(tmp_path: Path) -> None:
    output_dir = tmp_path / "notes"
    outside = tmp_path / "outside"
    output_dir.mkdir()
    outside.mkdir()
    (output_dir / "link").symlink_to(outside, target_is_directory=True)
    settings = load_settings(tools={"markdown_output_dir": str(output_dir)})

    result = await _executor(MarkdownWriterTool()).execute(
        ToolCall(
            id="c1",
            name="write_markdown",
            arguments={"filename": "link/evil.md", "content": "# nope"},
        ),
        make_tool_context(settings=settings),
    )

    assert result.ok is False
    assert not (outside / "evil.md").exists()


async def test_absolute_paths_and_non_markdown_files_are_rejected(
    tmp_path: Path,
) -> None:
    settings = load_settings(tools={"markdown_output_dir": str(tmp_path / "notes")})
    context = make_tool_context(settings=settings)
    executor = _executor(MarkdownWriterTool())

    absolute = await executor.execute(
        ToolCall(
            id="c1",
            name="write_markdown",
            arguments={"filename": str(tmp_path / "abs.md"), "content": "x"},
        ),
        context,
    )
    plain = await executor.execute(
        ToolCall(
            id="c2",
            name="write_markdown",
            arguments={"filename": "note.txt", "content": "x"},
        ),
        context,
    )

    assert absolute.ok is False
    assert "relative" in (absolute.error or "")
    assert plain.ok is False
    assert "'.md'" in (plain.error or "")


async def test_an_existing_file_is_not_overwritten(tmp_path: Path) -> None:
    settings = load_settings(tools={"markdown_output_dir": str(tmp_path / "notes")})
    context = make_tool_context(settings=settings)
    executor = _executor(MarkdownWriterTool())
    call = ToolCall(
        id="c1",
        name="write_markdown",
        arguments={"filename": "note.md", "content": "first"},
    )

    first = await executor.execute(call, context)
    second = await executor.execute(call, context)

    assert first.ok is True
    assert second.ok is False
    assert "already exists" in (second.error or "")
    assert (tmp_path / "notes" / "note.md").read_text(encoding="utf-8") == "first"


async def test_remembered_fact_is_scoped_to_the_current_persona() -> None:
    remembered: list[tuple[str, str | None]] = []
    executor = _executor(RememberFactTool())

    result = await executor.execute(
        ToolCall(id="c1", name="remember_fact", arguments={"text": "I like tea."}),
        make_tool_context(persona_id="p1", remembered=remembered),
    )

    assert result.ok is True
    assert remembered == [("I like tea.", "p1")]
    assert "fact-" in result.output


async def test_blank_fact_and_missing_arguments_are_reported() -> None:
    remembered: list[tuple[str, str | None]] = []
    context = make_tool_context(persona_id="p1", remembered=remembered)
    executor = _executor(RememberFactTool())

    blank = await executor.execute(
        ToolCall(id="c1", name="remember_fact", arguments={"text": "   "}), context
    )
    missing = await executor.execute(
        ToolCall(id="c2", name="remember_fact", arguments={}), context
    )

    assert blank.ok is False
    assert "blank" in (blank.error or "")
    assert missing.ok is False
    assert "Invalid arguments" in (missing.error or "")
    assert remembered == []
