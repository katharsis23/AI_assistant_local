"""Provider names and factory lookups used by the composition root.

Each replaceable provider family has a small ``StrEnum`` of the names that
configuration may use, and a plain mapping from those names to the factory that
builds the provider from :class:`~assistant.config.settings.Settings`. The
mappings themselves live in :mod:`assistant.bootstrap` (``LLM_REGISTRY``,
``DATABASE_REGISTRY``, ``RETRIEVER_REGISTRY``): registration is an explicit dict
literal, never an import side effect (``CLASS_DIAGRAM.md`` §5 and §9). Unknown
names raise :class:`ConfigError` listing the registered names (EC-01).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from enum import StrEnum

from assistant.config.settings import Settings
from assistant.errors import ConfigError
from assistant.llm.protocol import LLMProvider
from assistant.memory.protocol import Retriever
from assistant.persistence.protocol import DatabaseProvider
from assistant.tools.api import Tool


class LLMProviderName(StrEnum):
    """Names accepted by ``llm.provider``."""

    ollama = "ollama"
    deepseek = "deepseek"
    gemini = "gemini"
    llama_cpp = "llama_cpp"


class DatabaseProviderName(StrEnum):
    """Names accepted by ``database.provider``."""

    sqlite = "sqlite"


class RetrieverName(StrEnum):
    """Names accepted by ``rag.retriever``."""

    rag = "rag"


class ToolName(StrEnum):
    """Built-in tool names accepted by ``tools.enabled``."""

    remember_fact = "remember_fact"
    write_markdown = "write_markdown"


LLMFactory = Callable[[Settings], LLMProvider]
DatabaseFactory = Callable[[Settings], DatabaseProvider]
RetrieverFactory = Callable[[Settings], Retriever]
# Tools need no constructor arguments: everything they may use arrives in
# ``ToolContext`` for the current turn (``tools/api.py``).
ToolFactory = Callable[[], Tool]


def create_llm(
    name: str,
    factories: Mapping[LLMProviderName, LLMFactory],
    settings: Settings,
) -> LLMProvider:
    """Build the LLM provider registered under ``name``."""
    try:
        factory = factories[LLMProviderName(name)]
    except (ValueError, KeyError):
        raise _unknown("LLM provider", name, factories) from None
    return factory(settings)


def create_database(
    name: str,
    factories: Mapping[DatabaseProviderName, DatabaseFactory],
    settings: Settings,
) -> DatabaseProvider:
    """Build the database provider registered under ``name``."""
    try:
        factory = factories[DatabaseProviderName(name)]
    except (ValueError, KeyError):
        raise _unknown("database provider", name, factories) from None
    return factory(settings)


def create_retriever(
    name: str,
    factories: Mapping[RetrieverName, RetrieverFactory],
    settings: Settings,
) -> Retriever:
    """Build the retriever registered under ``name``."""
    try:
        factory = factories[RetrieverName(name)]
    except (ValueError, KeyError):
        raise _unknown("retriever", name, factories) from None
    return factory(settings)


def _unknown(kind: str, name: str, names: Iterable[StrEnum]) -> ConfigError:
    """Describe an unknown name and list what is registered (EC-01)."""
    available = ", ".join(sorted(item.value for item in names)) or "<none>"
    return ConfigError(
        f"Unknown {kind} {name!r}. Available: {available}.",
        code="unknown_provider",
    )
