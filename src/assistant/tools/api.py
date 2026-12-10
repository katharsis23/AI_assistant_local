"""Unified tool API: the contract between tools and the core.

A tool is an independent module, not part of the core. It exposes ``name``,
``description``, a Pydantic ``args_model`` and an ``async execute(args,
context)`` method. Everything a tool may reach is passed in :class:`ToolContext`
for the current chat turn, so a tool never imports the pipeline, the database
controller or a retrieval backend. This module is the only import a third-party
tool package needs (``TOOLS.md``, ``CLASS_DIAGRAM.md`` §5).

Failures are data, not exceptions: :class:`ToolExecutor` turns a failing tool
into ``ToolResult(ok=False, error=...)`` (EC-04).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from pydantic import BaseModel

from assistant.config.settings import Settings
from assistant.models import MemoryEntry

#: Core capability that indexes *and* persists one explicit fact. Tools call it
#: instead of receiving the memory service and the database controller.
RememberFact = Callable[[str, str | None], Awaitable[MemoryEntry]]


class ToolResult(BaseModel):
    """Outcome of one tool call; ``ok=False`` carries ``error``."""

    ok: bool
    output: str = ""
    error: str | None = None


@dataclass(frozen=True, slots=True)
class ToolContext:
    """Host capabilities available to a tool during one chat turn.

    ``settings`` is the validated configuration, ``persona_id`` scopes memory
    operations to the active persona and ``remember`` is the core's
    remember-a-fact use case (index plus persistence). Capabilities are added
    here deliberately, only when a real tool needs one (``DEV_RULES`` rule 6).
    """

    settings: Settings
    remember: RememberFact
    persona_id: str | None = None


@runtime_checkable
class Tool(Protocol):
    """Replaceable tool boundary; validated by :class:`ToolExecutor`."""

    name: str
    description: str
    args_model: type[BaseModel]

    async def execute(self, args: BaseModel, context: ToolContext) -> ToolResult: ...
