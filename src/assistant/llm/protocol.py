"""LLM provider contract and LLM-specific request/response models.

``LLMProvider`` is one of the five replacement boundaries (``CLASS_DIAGRAM.md``
§5). Concrete adapters translate vendor payloads at the edge.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field

from assistant.models import GenerationOptions, Message, ToolCall, ToolSpec, Usage


class LLMCapabilities(BaseModel):
    """What a concrete provider declares it can do (ADR-022, B5, B6).

    Capabilities are configuration, not a live probe: an adapter reports them
    from ``llm.provider_config`` without touching the network. The facade reads
    one snapshot at composition and shares it with the budget
    (``context_window``), the tool specs (``tool_calling``), the streaming gate
    (``streaming``) and diagnostics; the conservative defaults mean "nothing
    assumed". ``structured_output`` is reported metadata only: no
    ``GenerationOptions`` field requests structured output yet, so adapters
    report ``false`` and no caller may rely on it.
    """

    tool_calling: bool = False
    structured_output: bool = False
    streaming: bool = False
    context_window: int | None = None


class LLMRequest(BaseModel):
    messages: list[Message]
    tools: list[ToolSpec] = Field(default_factory=list)
    options: GenerationOptions = Field(default_factory=GenerationOptions)


class LLMResponse(BaseModel):
    message: Message
    finish_reason: str = "stop"
    usage: Usage | None = None


class LLMStreamEvent(BaseModel):
    """One event of a streamed generation (B6).

    ``delta`` carries new reply text. The final event (``done=True``) carries
    the completed tool calls, the finish reason and the usage, so the core never
    sees a vendor chunk shape or a half-assembled tool call: assembling them is
    the adapter's job. A provider without native streaming yields one event
    with the whole reply as ``delta`` and ``done=True``.
    """

    delta: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    finish_reason: str | None = None
    usage: Usage | None = None
    done: bool = False


@runtime_checkable
class LLMProvider(Protocol):
    """Replaceable text-generation boundary."""

    @property
    def capabilities(self) -> LLMCapabilities: ...

    async def generate(self, request: LLMRequest) -> LLMResponse: ...

    def stream(self, request: LLMRequest) -> AsyncIterator[LLMStreamEvent]: ...

    async def aclose(self) -> None: ...
