"""Loading tools from independently distributed modules (``TOOLS.md``).

A tool module is any importable module that exports ``TOOLS``: a sequence of
:class:`~assistant.tools.api.Tool` instances. It imports only
:mod:`assistant.tools.api`, so it can live in a separate package or repository.
Module paths are configured explicitly under ``tools.modules``; nothing is
discovered by import side effects (``CLASS_DIAGRAM.md`` §9).
"""

from __future__ import annotations

import importlib
import re
from collections.abc import Mapping, Sequence

from pydantic import BaseModel

from assistant.config.settings import ToolsSettings
from assistant.errors import ConfigError
from assistant.registry import ToolFactory, ToolName
from assistant.tools.api import Tool

#: Every tool module exports its tools under this name.
TOOLS_ATTRIBUTE = "TOOLS"
_TOOL_NAME = re.compile(r"[a-z][a-z0-9_]*")


def build_tools(
    settings: ToolsSettings,
    factories: Mapping[ToolName, ToolFactory],
) -> list[Tool]:
    """Instantiate the enabled built-in tools plus every configured module."""
    tools: list[Tool] = []
    for name in settings.enabled:
        try:
            factory = factories[ToolName(name)]
        except (ValueError, KeyError):
            raise _unknown_tool(name, factories) from None
        tools.append(factory())
    tools.extend(load_tools(settings.modules))
    return tools


def load_tools(module_paths: Sequence[str]) -> list[Tool]:
    """Import each module and return the tools it exports."""
    tools: list[Tool] = []
    for module_path in module_paths:
        tools.extend(_load_module(module_path))
    return tools


def validate_tool(tool: object, *, source: str) -> None:
    """Reject a malformed tool before it can reach the model or the core."""
    name = getattr(tool, "name", None)
    if not isinstance(name, str) or not _TOOL_NAME.fullmatch(name):
        raise ConfigError(
            f"Tool from {source!r} has an invalid name {name!r}; use lower_snake_case.",
            code="invalid_tool",
        )
    description = getattr(tool, "description", None)
    if not isinstance(description, str) or not description.strip():
        raise ConfigError(
            f"Tool {name!r} from {source!r} must have a non-empty description.",
            code="invalid_tool",
        )
    args_model = getattr(tool, "args_model", None)
    if not (isinstance(args_model, type) and issubclass(args_model, BaseModel)):
        raise ConfigError(
            f"Tool {name!r} from {source!r} must set args_model to a BaseModel subclass.",
            code="invalid_tool",
        )
    if not callable(getattr(tool, "execute", None)):
        raise ConfigError(
            f"Tool {name!r} from {source!r} must define an async execute method.",
            code="invalid_tool",
        )


def _load_module(module_path: str) -> list[Tool]:
    try:
        module = importlib.import_module(module_path)
    except Exception as exc:  # a broken module must not crash with a bare error
        raise ConfigError(
            f"Cannot import tool module {module_path!r}: {type(exc).__name__}: {exc}",
            code="invalid_tool_module",
        ) from exc
    exported = getattr(module, TOOLS_ATTRIBUTE, None)
    if exported is None:
        raise ConfigError(
            f"Tool module {module_path!r} must export {TOOLS_ATTRIBUTE} "
            "(a sequence of tools).",
            code="invalid_tool_module",
        )
    try:
        tools = list(exported)
    except TypeError:
        raise ConfigError(
            f"Tool module {module_path!r} exports {TOOLS_ATTRIBUTE} that is not "
            "a sequence of tools.",
            code="invalid_tool_module",
        ) from None
    for tool in tools:
        validate_tool(tool, source=module_path)
    return tools


def _unknown_tool(name: str, factories: Mapping[ToolName, ToolFactory]) -> ConfigError:
    """Describe an unknown tool name and list what is registered (EC-01)."""
    available = ", ".join(sorted(item.value for item in factories)) or "<none>"
    return ConfigError(
        f"Unknown tool {name!r}. Available: {available}.",
        code="unknown_tool",
    )
