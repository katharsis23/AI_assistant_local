"""Public API surface: facade, factory, DTOs and errors.

Adapters (FastAPI, Qt, scripts, tests) import only from here
(``CLASS_DIAGRAM.md`` §2).
"""

from assistant.bootstrap import build_assistant
from assistant.core.assistant import Assistant
from assistant.errors import (
    AssistantError,
    ConfigError,
    InvalidProviderResponse,
    InvalidRequest,
    MemoryIndexError,
    NotFound,
    ProviderError,
    ProviderTimeout,
    ProviderUnavailable,
    StorageError,
    TransportError,
    UnsupportedCapability,
)
from assistant.models import (
    Chat,
    ChatRequest,
    ChatResult,
    ChatState,
    CreateChatRequest,
    DiagnosticsReport,
    ErrorResponse,
    ExpressionEvent,
    HealthReport,
    MemoryEntry,
    Message,
    Persona,
    RememberRequest,
    RetrievedChunk,
    Role,
    StoredMessage,
    ToolCall,
    ToolEvent,
    ToolSpec,
)

__all__ = [
    "Assistant",
    "AssistantError",
    "Chat",
    "ChatRequest",
    "ChatResult",
    "ChatState",
    "ConfigError",
    "CreateChatRequest",
    "DiagnosticsReport",
    "ErrorResponse",
    "ExpressionEvent",
    "HealthReport",
    "InvalidProviderResponse",
    "InvalidRequest",
    "MemoryEntry",
    "MemoryIndexError",
    "Message",
    "NotFound",
    "Persona",
    "ProviderError",
    "ProviderTimeout",
    "ProviderUnavailable",
    "RememberRequest",
    "RetrievedChunk",
    "Role",
    "StorageError",
    "StoredMessage",
    "ToolCall",
    "ToolEvent",
    "ToolSpec",
    "TransportError",
    "UnsupportedCapability",
    "build_assistant",
]
