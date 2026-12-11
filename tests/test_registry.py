"""Provider registries: enum names, factory lookup and EC-01 error messages."""

from __future__ import annotations

import pytest

from assistant.bootstrap import (
    DATABASE_REGISTRY,
    LLM_REGISTRY,
    RETRIEVER_REGISTRY,
    build_assistant,
)
from assistant.config.settings import load_settings
from assistant.errors import ConfigError
from assistant.registry import (
    DatabaseProviderName,
    LLMProviderName,
    RetrieverName,
    create_database,
    create_llm,
    create_retriever,
)
from tests.fakes import FakeLLMProvider, InMemoryDatabase, InMemoryRetriever


def test_registered_factory_builds_the_provider() -> None:
    llm = FakeLLMProvider(reply="hi")
    factories = {LLMProviderName.ollama: lambda _settings: llm}

    assert create_llm("ollama", factories, load_settings()) is llm


def test_unknown_provider_name_lists_registered_names() -> None:
    factories = {LLMProviderName.ollama: lambda _settings: FakeLLMProvider(reply="hi")}

    with pytest.raises(ConfigError) as excinfo:
        create_llm("missing", factories, load_settings())

    assert "missing" in str(excinfo.value)
    assert "ollama" in str(excinfo.value)


def test_registered_name_without_a_factory_is_rejected() -> None:
    factories = {LLMProviderName.ollama: lambda _settings: FakeLLMProvider(reply="hi")}

    with pytest.raises(ConfigError) as excinfo:
        create_llm("remote", factories, load_settings())

    assert "remote" in str(excinfo.value)
    assert "ollama" in str(excinfo.value)


def test_database_and_retriever_lookups_build_providers() -> None:
    settings = load_settings()

    database = create_database(
        "sqlite",
        {DatabaseProviderName.sqlite: lambda _settings: InMemoryDatabase()},
        settings,
    )
    retriever = create_retriever(
        "rag",
        {RetrieverName.rag: lambda _settings: InMemoryRetriever()},
        settings,
    )

    assert isinstance(database, InMemoryDatabase)
    assert isinstance(retriever, InMemoryRetriever)


def test_builtin_registries_cover_every_configurable_name() -> None:
    assert set(LLM_REGISTRY) == set(LLMProviderName)
    assert set(DATABASE_REGISTRY) == set(DatabaseProviderName)
    assert set(RETRIEVER_REGISTRY) == set(RetrieverName)


async def test_build_assistant_rejects_an_unknown_provider() -> None:
    settings = load_settings(llm={"provider": "missing"})

    with pytest.raises(ConfigError):
        await build_assistant(settings)
