"""The pipeline's bounded tool loop: execution, history and limits (EC-04)."""

from __future__ import annotations

from assistant.config.settings import Settings, load_settings
from assistant.core.assistant import Assistant
from assistant.llm.protocol import LLMResponse
from assistant.models import ChatRequest, Message, Persona, Role, ToolCall
from tests.fakes import EchoTool, FakeLLMProvider, InMemoryDatabase, InMemoryRetriever


def _tool_call(call_id: str = "c1", text: str = "hi") -> Message:
    return Message(
        role=Role.assistant,
        tool_calls=[ToolCall(id=call_id, name="echo", arguments={"text": text})],
    )


def _assistant(
    llm: FakeLLMProvider, settings: Settings | None = None
) -> tuple[Assistant, InMemoryDatabase]:
    database = InMemoryDatabase()
    database.personas["p1"] = Persona(
        id="p1", name="Test", system_prompt="You are helpful."
    )
    assistant = Assistant(
        settings=settings or load_settings(),
        llm=llm,
        database=database,
        retriever=InMemoryRetriever(),
        tools=[EchoTool()],
    )
    return assistant, database


async def test_requested_tool_is_executed_and_reported() -> None:
    llm = FakeLLMProvider(
        script=[
            LLMResponse(message=_tool_call()),
            LLMResponse(message=Message(role=Role.assistant, content="done")),
        ],
        tool_calling=True,
    )
    assistant, database = _assistant(llm)

    result = await assistant.chat(ChatRequest(persona_id="p1", text="echo hi"))

    assert result.message.message.content == "done"
    assert [
        (event.tool_name, event.ok, event.summary) for event in result.tool_events
    ] == [("echo", True, "hi")]
    assert result.warnings == []
    stored = database.messages[result.chat_id]
    assert [item.message.role for item in stored] == [
        Role.user,
        Role.assistant,
        Role.tool,
        Role.assistant,
    ]
    assert stored[2].message.tool_call_id == "c1"
    assert llm.requests[0].tools
    assert llm.requests[1].messages[-1].role == Role.tool
    await assistant.close()


async def test_unknown_tool_is_reported_as_a_failure() -> None:
    llm = FakeLLMProvider(
        script=[
            LLMResponse(
                message=Message(
                    role=Role.assistant,
                    tool_calls=[ToolCall(id="c9", name="missing", arguments={})],
                )
            ),
            LLMResponse(message=Message(role=Role.assistant, content="sorry")),
        ],
        tool_calling=True,
    )
    assistant, _ = _assistant(llm)

    result = await assistant.chat(ChatRequest(persona_id="p1", text="?"))

    assert result.message.message.content == "sorry"
    assert result.tool_events[0].ok is False
    assert "Unknown tool" in result.tool_events[0].summary
    await assistant.close()


async def test_tool_schemas_are_sent_only_to_capable_models() -> None:
    llm = FakeLLMProvider(tool_calling=False)
    assistant, _ = _assistant(llm)

    await assistant.chat(ChatRequest(persona_id="p1", text="hello"))

    assert llm.requests[0].tools == []
    await assistant.close()


async def test_tool_loop_is_bounded_and_reported() -> None:
    settings = load_settings(tools={"max_iterations": 2})
    llm = FakeLLMProvider(
        script=[
            LLMResponse(message=_tool_call("c1")),
            LLMResponse(message=_tool_call("c2")),
            LLMResponse(message=_tool_call("c3")),
        ],
        tool_calling=True,
    )
    assistant, _ = _assistant(llm, settings=settings)

    result = await assistant.chat(ChatRequest(persona_id="p1", text="echo again"))

    assert len(llm.requests) == 3  # the first answer plus two tool rounds
    assert len(result.tool_events) == 2
    assert result.warnings[0].startswith("Tool loop stopped after 2 iteration")
    assert "could not finish" in result.message.message.content
    await assistant.close()


async def test_every_tool_loop_request_carries_the_configured_options() -> None:
    settings = load_settings(
        llm={
            "provider": "ollama",
            "model": "fake-model",
            "options": {"temperature": 0.3, "top_p": 0.8, "max_tokens": 64},
        }
    )
    llm = FakeLLMProvider(
        script=[
            LLMResponse(message=_tool_call()),
            LLMResponse(message=Message(role=Role.assistant, content="done")),
        ],
        tool_calling=True,
    )
    assistant, _ = _assistant(llm, settings=settings)

    await assistant.chat(ChatRequest(persona_id="p1", text="echo hi"))

    assert len(llm.requests) == 2
    for request in llm.requests:
        assert request.options.temperature == 0.3
        assert request.options.top_p == 0.8
        assert request.options.max_tokens == 64
    await assistant.close()
