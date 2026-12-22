"""LLM provider contract and LLM-specific request/response models.

``LLMProvider`` is one of the five replacement boundaries (``CLASS_DIAGRAM.md``
§5). Concrete adapters translate vendor payloads at the edge.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field

from assistant.models import GenerationOptions, Message, ToolSpec, Usage


class LLMCapabilities(BaseModel):
    """What a concrete provider declares it can do (ADR-022, B5).

    Capabilities are configuration, not a live probe: an adapter reports them
    from ``llm.provider_config`` without touching the network. The facade reads
    one snapshot at composition and shares it with the budget
    (``context_window``), the tool specs (``tool_calling``) and diagnostics;
    the conservative defaults mean "nothing assumed". ``structured_output`` is
    reported metadata only: no ``GenerationOptions`` field requests structured
    output yet, so adapters report ``false`` and no caller may rely on it.
    """

    tool_calling: bool = False
    structured_output: bool = False
    context_window: int | None = None


class LLMRequest(BaseModel):
    messages: list[Message]
    tools: list[ToolSpec] = Field(default_factory=list)
    options: GenerationOptions = Field(default_factory=GenerationOptions)


class LLMResponse(BaseModel):
    message: Message
    finish_reason: str = "stop"
    usage: Usage | None = None


@runtime_checkable
class LLMProvider(Protocol):
    """Replaceable text-generation boundary."""

    @property
    def capabilities(self) -> LLMCapabilities: ...

    async def generate(self, request: LLMRequest) -> LLMResponse: ...

    async def aclose(self) -> None: ...
