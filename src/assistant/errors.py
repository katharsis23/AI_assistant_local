"""Typed application errors with stable machine-readable codes.

Every error crossing :mod:`assistant.api` derives from :class:`AssistantError`
and carries a stable ``code`` (``CLASS_DIAGRAM.md`` §2 and §6).
"""

from __future__ import annotations


class AssistantError(Exception):
    """Base class for all errors raised by the assistant."""

    code: str = "assistant_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code


class ConfigError(AssistantError):
    """Invalid, missing or unsupported configuration (EC-01)."""

    code = "config_error"


class InvalidRequest(AssistantError):
    """The caller supplied an invalid request."""

    code = "invalid_request"


class NotFound(AssistantError):
    """A requested entity does not exist."""

    code = "not_found"


class ProviderError(AssistantError):
    """Base class for failures originating in a provider adapter (EC-02)."""

    code = "provider_error"


class ProviderUnavailable(ProviderError):
    code = "provider_unavailable"


class ProviderTimeout(ProviderError):
    code = "provider_timeout"


class UnsupportedCapability(ProviderError):
    code = "unsupported_capability"


class InvalidProviderResponse(ProviderError):
    code = "invalid_provider_response"


class StorageError(AssistantError):
    """Failure while reading or writing persisted data (EC-07)."""

    code = "storage_error"


class MemoryIndexError(AssistantError):
    """Failure while indexing or deleting memory (EC-11).

    Named to avoid shadowing the built-in ``MemoryError``.
    """

    code = "memory_index_error"


class TransportError(AssistantError):
    """Failure while preparing or tearing down the transport endpoint (EC-10).

    Covers the Unix domain socket lifecycle: an unusable directory, a taken
    socket path, a non-socket file where the socket belongs and permission
    problems (ADR-023/ADR-024).
    """

    code = "transport_error"
