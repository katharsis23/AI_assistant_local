"""End-to-end pipeline behaviour with in-memory fakes (no Ollama, no DB)."""

from __future__ import annotations

import pytest

from assistant.config.settings import load_settings
from assistant.core.assistant import Assistant
from assistant.errors import InvalidRequest
from assistant.models import ChatRequest, Persona
from tests.fakes import FakeLLMProvider, InMemoryDatabase, InMemoryRetriever


async def test_chat_end_to_end_with_fakes() -> None:
    settings = load_settings()
    database = InMemoryDatabase()
    await database.upsert_persona(
        Persona(id="p1", name="Test", system_prompt="You are helpful.")
    )
    llm = FakeLLMProvider(reply="Hi there")
    retriever = InMemoryRetriever()
    assistant = Assistant(
        settings=settings, llm=llm, database=database, retriever=retriever
    )

    result = await assistant.chat(ChatRequest(persona_id="p1", text="Hello"))

    assert result.message.message.content == "Hi there"
    assert result.chat_id
    assert llm.requests, "the LLM should have been called once"
    assert any(
        metadata.get("kind") == "turn" for _, metadata in retriever.docs.values()
    )

    await assistant.close()


async def test_empty_chat_text_is_rejected() -> None:
    assistant = Assistant(
        settings=load_settings(),
        llm=FakeLLMProvider(),
        database=InMemoryDatabase(),
        retriever=InMemoryRetriever(),
    )

    with pytest.raises(InvalidRequest):
        await assistant.chat(ChatRequest(persona_id="p1", text="   "))

    await assistant.close()
