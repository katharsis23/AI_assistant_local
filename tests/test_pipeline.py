"""End-to-end pipeline behaviour with in-memory fakes (no Ollama, no DB)."""

from __future__ import annotations

import pytest

from assistant.config.settings import load_settings
from assistant.core.assistant import Assistant
from assistant.errors import InvalidRequest
from assistant.llm.protocol import LLMResponse
from assistant.models import ChatRequest, Message, Persona, Role, ToolCall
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


async def test_delete_chat_purges_the_turn_embeddings() -> None:
    database = InMemoryDatabase()
    await database.upsert_persona(
        Persona(id="p1", name="Test", system_prompt="You are helpful.")
    )
    retriever = InMemoryRetriever()
    assistant = Assistant(
        settings=load_settings(),
        llm=FakeLLMProvider(reply="Hi"),
        database=database,
        retriever=retriever,
    )
    result = await assistant.chat(ChatRequest(persona_id="p1", text="Hello"))
    assert any(
        metadata.get("kind") == "turn" for _, metadata in retriever.docs.values()
    )

    await assistant.delete_chat(result.chat_id)

    assert await database.get_chat(result.chat_id) is None
    assert retriever.docs == {}
    await assistant.close()


def _expression_persona() -> Persona:
    return Persona(
        id="p1",
        name="Test",
        system_prompt="You are helpful.",
        default_expression="neutral",
        expressions={"neutral": "neutral.png", "happy": "happy.png"},
    )


async def _expression_assistant(
    script: list[LLMResponse], *, tool_calling: bool
) -> tuple[Assistant, FakeLLMProvider]:
    database = InMemoryDatabase()
    await database.upsert_persona(_expression_persona())
    llm = FakeLLMProvider(script=script, tool_calling=tool_calling)
    assistant = Assistant(
        settings=load_settings(),
        llm=llm,
        database=database,
        retriever=InMemoryRetriever(),
    )
    return assistant, llm


async def test_pipeline_applies_a_valid_expression_tool_call() -> None:
    call = ToolCall(
        id="t1", name="set_expression", arguments={"expression_id": "happy"}
    )
    script = [
        LLMResponse(message=Message(role=Role.assistant, tool_calls=[call])),
        LLMResponse(message=Message(role=Role.assistant, content="Yay!")),
    ]
    assistant, llm = await _expression_assistant(script, tool_calling=True)

    result = await assistant.chat(ChatRequest(persona_id="p1", text="hi"))

    assert result.expression is not None
    assert result.expression.expression_id == "happy"
    assert result.expression.image_ref == "happy.png"
    assert result.expression.fallback_used is False
    assert any(spec.name == "set_expression" for spec in llm.requests[0].tools)
    await assistant.close()


async def test_pipeline_falls_back_for_an_unknown_expression() -> None:
    call = ToolCall(
        id="t1", name="set_expression", arguments={"expression_id": "angry"}
    )
    script = [
        LLMResponse(message=Message(role=Role.assistant, tool_calls=[call])),
        LLMResponse(message=Message(role=Role.assistant, content="Okay")),
    ]
    assistant, _ = await _expression_assistant(script, tool_calling=True)

    result = await assistant.chat(ChatRequest(persona_id="p1", text="hi"))

    assert result.expression is not None
    assert result.expression.expression_id == "neutral"
    assert result.expression.image_ref == "neutral.png"
    assert result.expression.fallback_used is True
    assert any(
        event.tool_name == "set_expression" and not event.ok
        for event in result.tool_events
    )
    await assistant.close()


async def test_pipeline_uses_the_default_expression_without_a_call() -> None:
    script = [LLMResponse(message=Message(role=Role.assistant, content="Hi"))]
    assistant, _ = await _expression_assistant(script, tool_calling=True)

    result = await assistant.chat(ChatRequest(persona_id="p1", text="hi"))

    assert result.expression is not None
    assert result.expression.expression_id == "neutral"
    assert result.expression.fallback_used is False
    await assistant.close()


async def test_pipeline_skips_the_expression_tool_without_tool_calling() -> None:
    script = [LLMResponse(message=Message(role=Role.assistant, content="Hi"))]
    assistant, llm = await _expression_assistant(script, tool_calling=False)

    result = await assistant.chat(ChatRequest(persona_id="p1", text="hi"))

    assert llm.requests[0].tools == []
    assert result.expression is not None
    assert result.expression.expression_id == "neutral"
    await assistant.close()
