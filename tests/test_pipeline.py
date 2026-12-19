"""End-to-end pipeline behaviour with in-memory fakes (no Ollama, no DB)."""

from __future__ import annotations

import pytest

from assistant.config.settings import Settings, load_settings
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


# =========================================================================
# Generation options (A4): configured options reach every request
# =========================================================================


async def _plain_assistant(
    options: dict[str, object] | None = None,
) -> tuple[Assistant, FakeLLMProvider, Settings]:
    llm_config: dict[str, object] = {"provider": "ollama", "model": "fake-model"}
    if options is not None:
        llm_config["options"] = options
    settings = load_settings(llm=llm_config)
    database = InMemoryDatabase()
    await database.upsert_persona(
        Persona(id="p1", name="Test", system_prompt="You are helpful.")
    )
    llm = FakeLLMProvider(reply="Hi")
    assistant = Assistant(
        settings=settings, llm=llm, database=database, retriever=InMemoryRetriever()
    )
    return assistant, llm, settings


async def test_the_pipeline_forwards_the_configured_generation_options() -> None:
    assistant, llm, _ = await _plain_assistant(
        {
            "temperature": 0.2,
            "top_p": 0.9,
            "max_tokens": 128,
            "stop": ["END"],
        }
    )

    await assistant.chat(ChatRequest(persona_id="p1", text="Hello"))

    options = llm.requests[0].options
    assert options.temperature == 0.2
    assert options.top_p == 0.9
    assert options.max_tokens == 128
    assert options.stop == ["END"]
    await assistant.close()


async def test_the_pipeline_forwards_the_default_generation_options() -> None:
    assistant, llm, settings = await _plain_assistant()

    await assistant.chat(ChatRequest(persona_id="p1", text="Hello"))

    options = llm.requests[0].options
    assert options.temperature == 0.7
    assert options.top_p == 1.0
    # B2: an unset max_tokens defaults to the output reserve, so the answer cap
    # and the context budget stay aligned.
    assert options.max_tokens == settings.context.reserved_output_tokens
    assert options.stop == []
    await assistant.close()


async def test_request_options_are_independent_of_the_settings() -> None:
    assistant, llm, settings = await _plain_assistant(
        {"temperature": 0.2, "max_tokens": 128}
    )

    await assistant.chat(ChatRequest(persona_id="p1", text="Hello"))
    # A provider that mutates its request must not change the shared settings.
    llm.requests[0].options.temperature = 0.99
    llm.requests[0].options.max_tokens = 4096
    assert settings.llm.options.temperature == 0.2
    assert settings.llm.options.max_tokens == 128

    await assistant.chat(ChatRequest(persona_id="p1", text="Again"))

    assert llm.requests[1].options.temperature == 0.2
    assert llm.requests[1].options.max_tokens == 128
    await assistant.close()
