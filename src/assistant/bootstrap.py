"""Composition root: provider/tool registries and ``build_assistant``.

Only this module imports concrete adapters from ``impl``
(``CLASS_DIAGRAM.md`` §1 rule 3 and §9). A registry is a plain dict from a
provider-name enum to its factory, so adding a provider is one dict entry plus
its name in the configuration. Tools are the same idea with a no-argument
factory: ``TOOLS_REGISTRY`` covers the built-ins and ``tools.modules`` adds
independently distributed ones (``assistant/tools/loader.py``).

``build_assistant`` is ``async`` and finishes the startup work (schema
migration plus the default-persona seed through ``Assistant.start()``); the
lifecycle is recorded in ADR-024.
"""

from __future__ import annotations

from contextlib import AsyncExitStack

from assistant.config.settings import Settings, load_settings
from assistant.core.assistant import Assistant
from assistant.llm.deepseek import DeepseekLLMProvider
from assistant.llm.gemini import GeminiLLMProvider
from assistant.llm.llama_cpp import LlamaCppProvider
from assistant.llm.ollama import OllamaProvider
from assistant.logging import get_logger
from assistant.memory.rag_adapter import RagRetriever
from assistant.persistence.sqlite import SQLiteProvider
from assistant.registry import (
    DatabaseFactory,
    DatabaseProviderName,
    LLMFactory,
    LLMProviderName,
    RetrieverFactory,
    RetrieverName,
    ToolFactory,
    ToolName,
    create_database,
    create_llm,
    create_retriever,
)
from assistant.tools.loader import build_tools
from assistant.tools.markdown_writer import MarkdownWriterTool
from assistant.tools.remember import RememberFactTool

logger = get_logger("core")

LLM_REGISTRY: dict[LLMProviderName, LLMFactory] = {
    LLMProviderName.ollama: OllamaProvider,
    LLMProviderName.deepseek: DeepseekLLMProvider,
    LLMProviderName.gemini: GeminiLLMProvider,
    LLMProviderName.llama_cpp: LlamaCppProvider,
}

DATABASE_REGISTRY: dict[DatabaseProviderName, DatabaseFactory] = {
    DatabaseProviderName.sqlite: SQLiteProvider,
}

RETRIEVER_REGISTRY: dict[RetrieverName, RetrieverFactory] = {
    RetrieverName.rag: RagRetriever,
}

TOOLS_REGISTRY: dict[ToolName, ToolFactory] = {
    ToolName.remember_fact: RememberFactTool,
    ToolName.write_markdown: MarkdownWriterTool,
}


async def build_assistant(settings: Settings | None = None) -> Assistant:
    """Create the facade, apply migrations and seed the default persona.

    The single composition root of the application. It is ``async`` because the
    provider opens and migrates its store lazily; doing that here makes an
    unusable or newer schema (EC-07) fail startup instead of ``health()``
    (ADR-024). If composition or startup fails, everything created so far is
    closed: an ``AsyncExitStack`` holds each provider's closer from the moment
    it exists, and ownership moves to the facade (the single closer from then
    on) once the facade is built. A cleanup failure is logged and never hides
    the original startup error.
    """
    settings = settings or load_settings()
    logger.info(
        "composing the assistant llm=%s model=%s database=%s retriever=%s",
        settings.llm.provider,
        settings.llm.model,
        settings.database.provider,
        settings.rag.retriever,
    )
    stack = AsyncExitStack()
    try:
        llm = create_llm(settings.llm.provider, LLM_REGISTRY, settings)
        stack.push_async_callback(llm.aclose)
        database = create_database(
            settings.database.provider, DATABASE_REGISTRY, settings
        )
        stack.push_async_callback(database.aclose)
        retriever = create_retriever(
            settings.rag.retriever, RETRIEVER_REGISTRY, settings
        )
        stack.push_async_callback(retriever.aclose)
        tools = build_tools(settings.tools, TOOLS_REGISTRY)
        assistant = Assistant(
            settings=settings,
            llm=llm,
            database=database,
            retriever=retriever,
            tools=tools,
        )
        # Ownership transfers to the facade: it closes the providers itself.
        stack.pop_all()
        stack.push_async_callback(assistant.close)
        await assistant.start()
    except BaseException:
        try:
            await stack.aclose()
        except Exception:
            logger.exception("cleanup after a failed startup raised")
        raise
    stack.pop_all()
    return assistant
