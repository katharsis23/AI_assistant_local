"""Tool modules: loading, validation and configured built-ins (EC-01/EC-04)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from assistant.bootstrap import TOOLS_REGISTRY
from assistant.config.settings import load_settings
from assistant.errors import ConfigError
from assistant.registry import ToolName
from assistant.tools.loader import build_tools, load_tools, validate_tool
from assistant.tools.markdown_writer import MarkdownWriterTool
from assistant.tools.registry import ToolRegistry
from tests.fakes import EchoArgs, EchoTool


def _noop(*_args: object) -> None:
    return None


def test_tool_module_exports_are_loaded() -> None:
    tools = load_tools(["tests.fake_tool_module"])

    assert [tool.name for tool in tools] == ["shout"]


def test_module_without_tools_export_is_rejected() -> None:
    with pytest.raises(ConfigError) as excinfo:
        load_tools(["json"])

    assert "TOOLS" in str(excinfo.value)
    assert excinfo.value.code == "invalid_tool_module"


def test_unimportable_module_is_rejected() -> None:
    with pytest.raises(ConfigError) as excinfo:
        load_tools(["tests.missing_tool_module"])

    assert "Cannot import" in str(excinfo.value)
    assert excinfo.value.code == "invalid_tool_module"


def test_valid_tool_passes_validation() -> None:
    validate_tool(EchoTool(), source="tests.fakes")


@pytest.mark.parametrize(
    "tool",
    [
        SimpleNamespace(
            name="Bad Name", description="d", args_model=EchoArgs, execute=_noop
        ),
        SimpleNamespace(
            name="echo", description=" ", args_model=EchoArgs, execute=_noop
        ),
        SimpleNamespace(name="echo", description="d", args_model=dict, execute=_noop),
        SimpleNamespace(
            name="echo", description="d", args_model=EchoArgs, execute=None
        ),
    ],
    ids=["bad-name", "empty-description", "args-not-a-model", "no-execute"],
)
def test_malformed_tools_are_rejected(tool: object) -> None:
    with pytest.raises(ConfigError) as excinfo:
        validate_tool(tool, source="tests.fake_tool_module")

    assert excinfo.value.code == "invalid_tool"


def test_enabled_builtin_tools_are_instantiated() -> None:
    settings = load_settings(tools={"enabled": ["write_markdown"]})

    tools = build_tools(settings.tools, TOOLS_REGISTRY)

    assert [type(tool) for tool in tools] == [MarkdownWriterTool]


def test_unknown_enabled_tool_lists_available_names() -> None:
    settings = load_settings(tools={"enabled": ["missing"]})

    with pytest.raises(ConfigError) as excinfo:
        build_tools(settings.tools, TOOLS_REGISTRY)

    assert "missing" in str(excinfo.value)
    assert "write_markdown" in str(excinfo.value)
    assert excinfo.value.code == "unknown_tool"


def test_configured_modules_are_added_to_the_enabled_tools() -> None:
    settings = load_settings(
        tools={"enabled": ["write_markdown"], "modules": ["tests.fake_tool_module"]}
    )

    tools = build_tools(settings.tools, TOOLS_REGISTRY)

    assert [tool.name for tool in tools] == ["write_markdown", "shout"]


def test_builtin_registry_covers_every_configurable_tool_name() -> None:
    assert set(TOOLS_REGISTRY) == set(ToolName)


def test_duplicate_tool_names_are_rejected() -> None:
    registry = ToolRegistry()
    registry.register(EchoTool())

    with pytest.raises(ConfigError) as excinfo:
        registry.register(EchoTool())

    assert excinfo.value.code == "duplicate_tool"
