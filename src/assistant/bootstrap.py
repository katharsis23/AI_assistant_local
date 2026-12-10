"""Composition root: provider registries and ``build_assistant``.

Only this module imports concrete adapters from ``impl``
(``CLASS_DIAGRAM.md`` §1 rule 3 and §9). A registry is a plain dict from a
provider-name enum to its factory, so adding a provider is one dict entry plus
its name in the configuration.
"""

from __future__ import annotations

from assistant.config.settings import Settings, load_settings
from assistant.core.assistant import Assistant
from assistant.llm.ollama import OllamaProvider
from assistant.llm.remote import RemoteLLMProvider
from assistant.memory.rag_adapter import RagRetriever
from assistant.persistence.sqlite import SQLiteProvider
from assistant.registry import (
    DatabaseFactory,
    DatabaseProviderName,
    LLMFactory,
    LLMProviderName,
    RetrieverFactory,
    RetrieverName,
    create_database,
    create_llm,
    create_retriever,
)

LLM_REGISTRY: dict[LLMProviderName, LLMFactory] = {
    LLMProviderName.ollama: OllamaProvider,
    LLMProviderName.remote: RemoteLLMProvider,
}

DATABASE_REGISTRY: dict[DatabaseProviderName, DatabaseFactory] = {
    DatabaseProviderName.sqlite: SQLiteProvider,
}

RETRIEVER_REGISTRY: dict[RetrieverName, RetrieverFactory] = {
    RetrieverName.rag: RagRetriever,
}


def build_assistant(settings: Settings | None = None) -> Assistant:
    """Create the facade; the single composition root of the application."""
    settings = settings or load_settings()
    return Assistant(
        settings=settings,
        llm=create_llm(settings.llm.provider, LLM_REGISTRY, settings),
        database=create_database(
            settings.database.provider, DATABASE_REGISTRY, settings
        ),
        retriever=create_retriever(
            settings.rag.retriever, RETRIEVER_REGISTRY, settings
        ),
    )
