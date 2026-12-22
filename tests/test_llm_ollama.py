"""Ollama adapter: request normalisation, response translation and EC-02 errors.

The adapter is the only place that knows Ollama's payload shape, so these tests
assert the boundary itself: what leaves the core and what comes back in.
Transport is replaced with ``httpx.MockTransport`` (no server, no new
dependency).
"""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from assistant.config.settings import Settings, load_settings
from assistant.errors import (
    ConfigError,
    InvalidProviderResponse,
    ProviderError,
    ProviderTimeout,
    ProviderUnavailable,
)
from assistant.llm.ollama import OllamaProvider
from assistant.llm.protocol import LLMCapabilities, LLMProvider, LLMRequest
from assistant.models import GenerationOptions, Message, Role, ToolCall, ToolSpec

Handler = Callable[[httpx.Request], httpx.Response]


def _settings(**provider_config: object) -> Settings:
    return load_settings(
        llm={
            "provider": "ollama",
            "model": "llama3.1",
            "provider_config": {"url": "http://ollama.test", **provider_config},
        }
    )


def _provider(handler: Handler, **provider_config: object) -> OllamaProvider:
    return OllamaProvider(
        _settings(**provider_config), transport=httpx.MockTransport(handler)
    )


def _request() -> LLMRequest:
    return LLMRequest(
        messages=[
            Message(role=Role.system, content="be nice"),
            Message(role=Role.user, content="Hello"),
            Message(role=Role.tool, content="42", tool_call_id="call-1"),
        ],
        tools=[
            ToolSpec(
                name="echo",
                description="Echo the given text.",
                parameters_schema={"type": "object", "properties": {}},
            )
        ],
        options=GenerationOptions(
            temperature=0.2,
            max_tokens=64,
            stop=["\n\n"],
            # A core concern must never reach the vendor payload.
            available_expressions={"happy": "happy.png"},
        ),
    )


def test_provider_satisfies_the_contract() -> None:
    provider = _provider(lambda request: httpx.Response(200, json={}))

    assert isinstance(provider, LLMProvider)
    assert isinstance(provider.capabilities, LLMCapabilities)


async def test_generate_normalises_request_and_response() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "model": "llama3.1",
                "message": {
                    "role": "assistant",
                    "content": "hi there",
                    "tool_calls": [
                        {"function": {"name": "echo", "arguments": {"text": "hi"}}}
                    ],
                },
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 11,
                "eval_count": 5,
            },
        )

    provider = _provider(handler)
    response = await provider.generate(_request())
    await provider.aclose()

    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert captured["url"] == "http://ollama.test/api/chat"
    assert payload["model"] == "llama3.1"
    assert payload["stream"] is False
    assert payload["messages"] == [
        {"role": "system", "content": "be nice"},
        {"role": "user", "content": "Hello"},
        # Ollama carries no tool-call ids; the pair stays in the core history.
        {"role": "tool", "content": "42"},
    ]
    assert payload["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "echo",
                "description": "Echo the given text.",
                "parameters": {"type": "object", "properties": {}},
            },
        }
    ]
    assert payload["options"] == {
        "temperature": 0.2,
        "top_p": 1.0,
        "num_predict": 64,
        "stop": ["\n\n"],
    }

    assert response.message.role is Role.assistant
    assert response.message.content == "hi there"
    assert [call.name for call in response.message.tool_calls] == ["echo"]
    assert response.message.tool_calls[0].arguments == {"text": "hi"}
    assert response.message.tool_calls[0].id
    assert response.finish_reason == "stop"
    assert response.usage is not None
    assert response.usage.prompt_tokens == 11
    assert response.usage.completion_tokens == 5
    assert response.usage.total_tokens == 16


async def test_tools_are_omitted_when_none_are_advertised() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"message": {"content": "ok"}})

    provider = _provider(handler)
    await provider.generate(LLMRequest(messages=[Message(role=Role.user, content="x")]))
    await provider.aclose()

    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert "tools" not in payload
    assert payload["options"] == {"temperature": 0.7, "top_p": 1.0}


async def test_pending_tool_calls_are_forwarded() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"message": {"content": "done"}})

    provider = _provider(handler)
    await provider.generate(
        LLMRequest(
            messages=[
                Message(
                    role=Role.assistant,
                    content="",
                    tool_calls=[ToolCall(id="call-1", name="echo", arguments={"t": 1})],
                )
            ]
        )
    )
    await provider.aclose()

    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["messages"] == [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "echo", "arguments": {"t": 1}}}],
        }
    ]


async def test_tool_arguments_sent_as_a_json_string_are_parsed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": "",
                    "tool_calls": [
                        {"function": {"name": "echo", "arguments": '{"text": "hi"}'}}
                    ],
                }
            },
        )

    provider = _provider(handler)
    response = await provider.generate(_request())
    await provider.aclose()

    assert response.message.tool_calls[0].arguments == {"text": "hi"}


async def test_unreachable_server_raises_provider_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    provider = _provider(handler)
    try:
        with pytest.raises(ProviderUnavailable):
            await provider.generate(_request())
    finally:
        await provider.aclose()


async def test_timeout_raises_provider_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("too slow", request=request)

    provider = _provider(handler)
    try:
        with pytest.raises(ProviderTimeout):
            await provider.generate(_request())
    finally:
        await provider.aclose()


async def test_http_error_status_is_a_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model 'llama3.1' not found"})

    provider = _provider(handler)
    try:
        with pytest.raises(ProviderError) as excinfo:
            await provider.generate(_request())
    finally:
        await provider.aclose()

    assert excinfo.value.code == "provider_error"
    assert "404" in str(excinfo.value)


async def test_non_json_body_raises_invalid_provider_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>not json</html>")

    provider = _provider(handler)
    try:
        with pytest.raises(InvalidProviderResponse):
            await provider.generate(_request())
    finally:
        await provider.aclose()


async def test_missing_message_raises_invalid_provider_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"done": True})

    provider = _provider(handler)
    try:
        with pytest.raises(InvalidProviderResponse):
            await provider.generate(_request())
    finally:
        await provider.aclose()


async def test_malformed_tool_call_raises_invalid_provider_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"tool_calls": [{"function": {}}]}})

    provider = _provider(handler)
    try:
        with pytest.raises(InvalidProviderResponse):
            await provider.generate(_request())
    finally:
        await provider.aclose()


def test_tool_calling_is_declared_by_configuration_not_detected() -> None:
    """MVP: no capability probing; the flag comes from ``provider_config``."""

    assert _provider(
        lambda request: httpx.Response(200, json={})
    ).capabilities.tool_calling
    disabled = _provider(
        lambda request: httpx.Response(200, json={}), tool_calling=False
    )

    assert disabled.capabilities.tool_calling is False
    # Structured output is not wired into ``GenerationOptions`` yet.
    assert disabled.capabilities.structured_output is False


def test_streaming_is_declared_by_configuration() -> None:
    assert _provider(
        lambda request: httpx.Response(200, json={})
    ).capabilities.streaming
    disabled = _provider(lambda request: httpx.Response(200, json={}), streaming=False)

    assert disabled.capabilities.streaming is False


def _ndjson(*chunks: dict[str, object]) -> bytes:
    return b"".join(json.dumps(chunk).encode() + b"\n" for chunk in chunks)


async def test_stream_normalises_ndjson_chunks_and_tool_calls() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            content=_ndjson(
                {"message": {"role": "assistant", "content": "hi "}, "done": False},
                {"message": {"role": "assistant", "content": "there"}, "done": False},
                {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {"function": {"name": "echo", "arguments": {"text": "hi"}}}
                        ],
                    },
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 3,
                    "eval_count": 2,
                },
            ),
        )

    provider = _provider(handler)
    events = [event async for event in provider.stream(_request())]
    await provider.aclose()

    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["stream"] is True
    assert [event.delta for event in events] == ["hi ", "there", ""]
    final = events[-1]
    assert final.done is True
    assert final.finish_reason == "stop"
    assert final.usage is not None
    assert final.usage.total_tokens == 5
    assert [call.name for call in final.tool_calls] == ["echo"]
    assert final.tool_calls[0].arguments == {"text": "hi"}


async def test_stream_falls_back_to_one_event_when_streaming_is_disabled() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200, json={"message": {"content": "whole reply"}, "done_reason": "stop"}
        )

    provider = _provider(handler, streaming=False)
    events = [event async for event in provider.stream(_request())]
    await provider.aclose()

    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["stream"] is False
    assert [(event.delta, event.done) for event in events] == [("whole reply", True)]


async def test_stream_error_status_is_a_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    provider = _provider(handler)
    try:
        with pytest.raises(ProviderError) as excinfo:
            _ = [event async for event in provider.stream(_request())]
    finally:
        await provider.aclose()

    assert "500" in str(excinfo.value)


async def test_stream_unreachable_server_raises_provider_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    provider = _provider(handler)
    try:
        with pytest.raises(ProviderUnavailable):
            _ = [event async for event in provider.stream(_request())]
    finally:
        await provider.aclose()


async def test_stream_non_json_line_raises_invalid_provider_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>not json</html>\n")

    provider = _provider(handler)
    try:
        with pytest.raises(InvalidProviderResponse):
            _ = [event async for event in provider.stream(_request())]
    finally:
        await provider.aclose()


def test_invalid_provider_config_raises_config_error() -> None:
    with pytest.raises(ConfigError):
        OllamaProvider(_settings(url=None))


async def test_max_tokens_caps_the_output_not_the_context_window() -> None:
    """``max_tokens`` maps to ``num_predict``; the window stays a capability."""

    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"message": {"content": "ok"}})

    provider = _provider(handler, context_window=4096)

    assert provider.capabilities.context_window == 4096
    await provider.generate(
        LLMRequest(
            messages=[Message(role=Role.user, content="x")],
            options=GenerationOptions(max_tokens=32),
        )
    )
    await provider.aclose()

    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["options"] == {
        "temperature": 0.7,
        "top_p": 1.0,
        "num_predict": 32,
    }
    # The context window is reported through capabilities and is never sent
    # as a generation option (the prompt budget is ``context.context_budget``).
    assert "num_ctx" not in payload["options"]
    assert "context_window" not in payload
