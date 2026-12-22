"""B6: streamed chat turns through the pipeline, the facade and the HTTP route."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import pytest
from fastapi.testclient import TestClient

from assistant.adapters.fastapi.app import create_app
from assistant.config.settings import load_settings
from assistant.core.assistant import Assistant
from assistant.errors import ProviderTimeout, UnsupportedCapability
from assistant.llm.protocol import LLMRequest, LLMResponse, LLMStreamEvent
from assistant.models import (
    ChatRequest,
    ChatStreamEvent,
    Message,
    Persona,
    Role,
    StreamEventType,
    ToolCall,
)
from tests.fakes import EchoTool, FakeLLMProvider, InMemoryDatabase, InMemoryRetriever


class FailingStreamLLM(FakeLLMProvider):
    """Yields one delta, then fails like a dropped provider connection (EC-02)."""

    async def stream(self, request: LLMRequest) -> AsyncIterator[LLMStreamEvent]:
        self.requests.append(request)
        yield LLMStreamEvent(delta="partial")
        raise ProviderTimeout("The model took too long to answer.")


def _database() -> InMemoryDatabase:
    database = InMemoryDatabase()
    database.personas["p1"] = Persona(
        id="p1", name="Test", system_prompt="You are helpful."
    )
    return database


def _assistant(
    llm: FakeLLMProvider, *, tools: bool = False
) -> tuple[Assistant, InMemoryDatabase]:
    database = _database()
    assistant = Assistant(
        settings=load_settings(llm={"provider": "ollama", "model": "fake-model"}),
        llm=llm,
        database=database,
        retriever=InMemoryRetriever(),
        tools=[EchoTool()] if tools else (),
    )
    return assistant, database


async def test_chat_stream_yields_deltas_then_the_persisted_result() -> None:
    llm = FakeLLMProvider(reply="hello world", streaming=True, chunk_size=4)
    assistant, database = _assistant(llm)

    stream = await assistant.chat_stream(ChatRequest(persona_id="p1", text="hi"))
    events = [event async for event in stream]

    assert [event.type for event in events] == [
        StreamEventType.delta,
        StreamEventType.delta,
        StreamEventType.delta,
        StreamEventType.done,
    ]
    assert (
        "".join(event.text for event in events if event.type is StreamEventType.delta)
        == "hello world"
    )
    final = events[-1].result
    assert final is not None
    assert final.message.message.content == "hello world"
    stored = database.messages[final.chat_id]
    assert [item.message.content for item in stored] == ["hi", "hello world"]
    await assistant.close()


async def test_chat_stream_runs_the_bounded_tool_loop() -> None:
    call = ToolCall(id="c1", name="echo", arguments={"text": "hi"})
    script = [
        LLMResponse(message=Message(role=Role.assistant, tool_calls=[call])),
        LLMResponse(message=Message(role=Role.assistant, content="done")),
    ]
    llm = FakeLLMProvider(script=script, tool_calling=True, streaming=True)
    assistant, database = _assistant(llm, tools=True)

    stream = await assistant.chat_stream(ChatRequest(persona_id="p1", text="echo hi"))
    events = [event async for event in stream]

    assert [event.type for event in events] == [
        StreamEventType.tool,
        StreamEventType.delta,
        StreamEventType.done,
    ]
    tool_event = events[0].tool_event
    assert tool_event is not None
    assert (tool_event.tool_name, tool_event.ok, tool_event.summary) == (
        "echo",
        True,
        "hi",
    )
    assert events[1].text == "done"
    final = events[-1].result
    assert final is not None
    assert final.message.message.content == "done"
    assert [event.tool_name for event in final.tool_events] == ["echo"]
    assert [item.message.role for item in database.messages[final.chat_id]] == [
        Role.user,
        Role.assistant,
        Role.tool,
        Role.assistant,
    ]
    assert any(spec.name == "echo" for spec in llm.requests[0].tools)
    await assistant.close()


async def test_chat_stream_applies_the_expression_tool() -> None:
    database = InMemoryDatabase()
    database.personas["p1"] = Persona(
        id="p1",
        name="Test",
        system_prompt="You are helpful.",
        default_expression="neutral",
        expressions={"neutral": "neutral.png", "happy": "happy.png"},
    )
    call = ToolCall(
        id="t1", name="set_expression", arguments={"expression_id": "happy"}
    )
    script = [
        LLMResponse(message=Message(role=Role.assistant, tool_calls=[call])),
        LLMResponse(message=Message(role=Role.assistant, content="Yay!")),
    ]
    llm = FakeLLMProvider(script=script, tool_calling=True, streaming=True)
    assistant = Assistant(
        settings=load_settings(llm={"provider": "ollama", "model": "fake-model"}),
        llm=llm,
        database=database,
        retriever=InMemoryRetriever(),
    )

    stream = await assistant.chat_stream(ChatRequest(persona_id="p1", text="hi"))
    events = [event async for event in stream]

    final = events[-1].result
    assert final is not None
    assert final.expression is not None
    assert final.expression.expression_id == "happy"
    assert final.expression.image_ref == "happy.png"
    await assistant.close()


async def test_streaming_without_the_capability_raises_before_any_side_effect() -> None:
    llm = FakeLLMProvider(reply="hi", streaming=False)
    assistant, database = _assistant(llm)

    with pytest.raises(UnsupportedCapability) as excinfo:
        await assistant.chat_stream(ChatRequest(persona_id="p1", text="hi"))

    assert excinfo.value.code == "unsupported_capability"
    assert database.chats == {}
    assert database.messages == {}
    assert llm.requests == []
    assert assistant.diagnostics().streaming is False
    await assistant.close()


async def test_a_mid_stream_failure_propagates_as_a_typed_error() -> None:
    llm = FailingStreamLLM(streaming=True)
    assistant, _ = _assistant(llm)

    stream = await assistant.chat_stream(ChatRequest(persona_id="p1", text="hi"))
    seen: list[ChatStreamEvent] = []
    with pytest.raises(ProviderTimeout):
        async for event in stream:
            seen.append(event)

    assert [event.text for event in seen] == ["partial"]
    await assistant.close()


# =========================================================================
# HTTP route: Server-Sent Events
# =========================================================================


def _app(llm: FakeLLMProvider) -> TestClient:
    settings = load_settings(llm={"provider": "ollama", "model": "fake-model"})

    async def factory() -> Assistant:
        assistant = Assistant(
            settings=settings,
            llm=llm,
            database=_database(),
            retriever=InMemoryRetriever(),
        )
        await assistant.start()
        return assistant

    return TestClient(create_app(settings, assistant_factory=factory))


def _sse_events(body: str) -> list[ChatStreamEvent]:
    return [
        ChatStreamEvent.model_validate(json.loads(line[len("data: ") :]))
        for line in body.splitlines()
        if line.startswith("data: ")
    ]


def test_http_chat_stream_returns_server_sent_events() -> None:
    llm = FakeLLMProvider(reply="hello world", streaming=True, chunk_size=4)
    with _app(llm) as client:
        with client.stream(
            "POST", "/chat/stream", json={"persona_id": "p1", "text": "hi"}
        ) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            body = "".join(response.iter_text())

    events = _sse_events(body)
    assert [event.type for event in events] == [
        StreamEventType.delta,
        StreamEventType.delta,
        StreamEventType.delta,
        StreamEventType.done,
    ]
    assert (
        "".join(event.text for event in events if event.type is StreamEventType.delta)
        == "hello world"
    )
    final = events[-1].result
    assert final is not None
    assert final.message.message.content == "hello world"


def test_http_chat_stream_reports_unsupported_capability_before_starting() -> None:
    llm = FakeLLMProvider(reply="hi", streaming=False)
    with _app(llm) as client:
        response = client.post("/chat/stream", json={"persona_id": "p1", "text": "hi"})

    assert response.status_code == 501
    assert response.json()["code"] == "unsupported_capability"


def test_http_chat_stream_rejects_empty_text_before_starting() -> None:
    llm = FakeLLMProvider(reply="hi", streaming=True)
    with _app(llm) as client:
        response = client.post("/chat/stream", json={"persona_id": "p1", "text": "   "})

    assert response.status_code == 400
    assert response.json()["code"] == "invalid_request"


def test_http_chat_stream_reports_a_late_failure_as_an_error_event() -> None:
    llm = FailingStreamLLM(streaming=True)
    with _app(llm) as client:
        with client.stream(
            "POST", "/chat/stream", json={"persona_id": "p1", "text": "hi"}
        ) as response:
            assert response.status_code == 200
            body = "".join(response.iter_text())

    events = _sse_events(body)
    assert [event.type for event in events] == [
        StreamEventType.delta,
        StreamEventType.error,
    ]
    assert events[0].text == "partial"
    error = events[-1].error
    assert error is not None
    assert error.code == "provider_timeout"
