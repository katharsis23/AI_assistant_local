"""Transport-neutral data models crossing API and provider boundaries.

All models are Pydantic ``BaseModel`` subclasses and JSON-serializable
(DEV_RULES rule 2; ``CLASS_DIAGRAM.md`` §4). LLM-only request/response types
live in :mod:`assistant.llm.protocol`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

#: Internal memory scope for facts that are not persona-scoped (EC-16). The
#: retrieval backend drops ``None`` tag values, so global facts need a concrete
#: tag value; the public :class:`MemoryEntry` still keeps ``persona_id=None``.
GLOBAL_PERSONA_SCOPE = "__global__"

#: Persona ids reserved for internal memory scopes. Every create/update path
#: rejects them, so a user persona can never claim the global scope (A5).
RESERVED_PERSONA_IDS: frozenset[str] = frozenset({GLOBAL_PERSONA_SCOPE})


class Role(StrEnum):
    """Chat message roles."""

    system = "system"
    user = "user"
    assistant = "assistant"
    tool = "tool"


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolSpec(BaseModel):
    name: str
    description: str
    parameters_schema: dict[str, Any] = Field(default_factory=dict)


class Message(BaseModel):
    role: Role
    content: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None


class GenerationOptions(BaseModel):
    temperature: float = 0.7
    top_p: float = 1.0
    max_tokens: int | None = None
    stop: list[str] = Field(default_factory=list)
    available_expressions: dict[str, str] | None = Field(
        default_factory=dict
    )  # Or use Persona model class at all
    # TODO: I think we should expand options with expressions and persona


class Usage(BaseModel):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class Persona(BaseModel):
    id: str
    name: str
    description: str = ""
    personality: str = ""
    system_prompt: str = ""
    default_expression: str = "neutral"
    expressions: dict[str, str] = Field(default_factory=dict)


class Chat(BaseModel):
    id: str
    persona_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class StoredMessage(BaseModel):
    id: str
    chat_id: str
    message: Message
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ExpressionEvent(BaseModel):
    expression_id: str
    image_ref: str | None = None
    fallback_used: bool = False


class ToolEvent(BaseModel):
    tool_name: str
    ok: bool
    summary: str = ""


class ChatResult(BaseModel):
    chat_id: str
    message: StoredMessage
    expression: ExpressionEvent | None = None
    tool_events: list[ToolEvent] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ChatRequest(BaseModel):
    chat_id: str | None = None
    persona_id: str
    text: str


class CreateChatRequest(BaseModel):
    """Body of ``POST /chats``; shared with the Qt bridge (ADR-023)."""

    persona_id: str


class RememberRequest(BaseModel):
    """Body of ``POST /memories``: store an explicit fact."""

    text: str
    persona_id: str | None = None


class ErrorResponse(BaseModel):
    """Stable error envelope for every transport (``CLASS_DIAGRAM.md`` §2)."""

    code: str
    message: str


class MemoryEntry(BaseModel):
    id: str
    persona_id: str | None = None
    text: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class RetrievedChunk(BaseModel):
    id: str
    text: str
    score: float = 0.0
    metadata: dict[str, Any] = Field(default_factory=dict)


class ChatState(BaseModel):
    chat: Chat
    persona: Persona
    history: list[StoredMessage] = Field(default_factory=list)


class HealthReport(BaseModel):
    llm_ok: bool = False
    database_ok: bool = False
    retriever_ok: bool = False
    details: dict[str, str] = Field(default_factory=dict)
