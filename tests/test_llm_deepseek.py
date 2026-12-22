"""DeepSeek adapter: OpenAI-compatible payload, secrets and EC-02 errors.

The API key never comes from a committed file: it is read from ``llm.api_key``
or from the environment variable named in ``provider_config.api_key_env``
(EC-09). Transport is replaced with ``httpx.MockTransport``.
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
from assistant.llm.deepseek import DeepseekLLMProvider
from assistant.llm.protocol import LLMCapabilities, LLMProvider, LLMRequest
from assistant.models import GenerationOptions, Message, Role, ToolCall, ToolSpec

Handler = Callable[[httpx.Request], httpx.Response]


def _settings(**llm: object) -> Settings:
    values: dict[str, object] = {
        "provider": "deepseek",
        "model": "deepseek-chat",
        "api_key": None,
        "provider_config": {
            "url": "https://deepseek.test/v1",
            "api_key_env": "ASSISTANT_TEST_DEEPSEEK_KEY",
        },
    }
    values.update(llm)
    return load_settings(llm=values)


def _provider(handler: Handler, **llm: object) -> DeepseekLLMProvider:
    return DeepseekLLMProvider(
        _settings(**{"api_key": "test-key", **llm}),
        transport=httpx.MockTransport(handler),
    )


def _request() -> LLMRequest:
    return LLMRequest(
        messages=[
            Message(role=Role.system, content="be nice"),
            Message(role=Role.user, content="Hello"),
        ],
        tools=[
            ToolSpec(
                name="echo",
                description="Echo the given text.",
                parameters_schema={"type": "object", "properties": {}},
            )
        ],
        options=GenerationOptions(
            temperature=0.3,
            max_tokens=128,
            stop=["END"],
            available_expressions={"happy": "happy.png"},
        ),
    )


def test_provider_satisfies_the_contract() -> None:
    provider = _provider(lambda request: httpx.Response(200, json={}))

    assert isinstance(provider, LLMProvider)
    assert isinstance(provider.capabilities, LLMCapabilities)
    assert provider.capabilities.tool_calling is True


async def test_generate_normalises_request_and_response() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("authorization")
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "id": "chat-1",
                "model": "deepseek-chat",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "hi there",
                            "tool_calls": [
                                {
                                    "id": "call_abc",
                                    "type": "function",
                                    "function": {
                                        "name": "echo",
                                        "arguments": '{"text": "hi"}',
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {
                    "prompt_tokens": 20,
                    "completion_tokens": 7,
                    "total_tokens": 27,
                },
            },
        )

    provider = _provider(handler)
    response = await provider.generate(_request())
    await provider.aclose()

    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert captured["url"] == "https://deepseek.test/v1/chat/completions"
    assert captured["authorization"] == "Bearer test-key"
    assert payload["model"] == "deepseek-chat"
    assert payload["stream"] is False
    assert payload["messages"] == [
        {"role": "system", "content": "be nice"},
        {"role": "user", "content": "Hello"},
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
    assert payload["temperature"] == 0.3
    assert payload["max_tokens"] == 128
    assert payload["stop"] == ["END"]
    # A core concern must never reach the vendor payload.
    assert "available_expressions" not in payload

    assert response.message.role is Role.assistant
    assert response.message.content == "hi there"
    assert response.message.tool_calls[0].id == "call_abc"
    assert response.message.tool_calls[0].name == "echo"
    assert response.message.tool_calls[0].arguments == {"text": "hi"}
    assert response.finish_reason == "tool_calls"
    assert response.usage is not None
    assert response.usage.total_tokens == 27


async def test_tool_history_is_serialised_for_the_vendor() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "done"}, "finish_reason": "stop"}]
            },
        )

    provider = _provider(handler)
    await provider.generate(
        LLMRequest(
            messages=[
                Message(
                    role=Role.assistant,
                    content="",
                    tool_calls=[
                        ToolCall(id="call_abc", name="echo", arguments={"t": 1})
                    ],
                ),
                Message(role=Role.tool, content="42", tool_call_id="call_abc"),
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
            "tool_calls": [
                {
                    "id": "call_abc",
                    "type": "function",
                    "function": {"name": "echo", "arguments": '{"t": 1}'},
                }
            ],
        },
        {"role": "tool", "content": "42", "tool_call_id": "call_abc"},
    ]
    assert "tools" not in payload
    assert "stop" not in payload


def _sse(*frames: dict[str, object]) -> str:
    body = "".join(f"data: {json.dumps(frame)}\n\n" for frame in frames)
    return f"{body}data: [DONE]\n\n"


async def test_stream_assembles_sse_deltas_usage_and_tool_fragments() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        captured["authorization"] = request.headers.get("authorization")
        return httpx.Response(
            200,
            text=_sse(
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": "Hel"},
                            "finish_reason": None,
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": "lo"},
                            "finish_reason": None,
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_abc",
                                        "function": {
                                            "name": "echo",
                                            "arguments": '{"text": ',
                                        },
                                    }
                                ]
                            },
                            "finish_reason": None,
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "function": {"arguments": '"hi"}'},
                                    }
                                ]
                            },
                            "finish_reason": None,
                        }
                    ]
                },
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
                {
                    "choices": [],
                    "usage": {
                        "prompt_tokens": 4,
                        "completion_tokens": 3,
                        "total_tokens": 7,
                    },
                },
            ),
        )

    provider = _provider(handler)
    events = [event async for event in provider.stream(_request())]
    await provider.aclose()

    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["stream"] is True
    assert payload["stream_options"] == {"include_usage": True}
    assert captured["authorization"] == "Bearer test-key"
    assert [event.delta for event in events] == ["Hel", "lo", ""]
    final = events[-1]
    assert final.done is True
    assert final.finish_reason == "tool_calls"
    assert final.usage is not None
    assert final.usage.total_tokens == 7
    assert final.tool_calls == [
        ToolCall(id="call_abc", name="echo", arguments={"text": "hi"})
    ]


async def test_stream_falls_back_to_one_event_when_streaming_is_disabled() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "whole reply"}}]},
        )

    provider = _provider(
        handler,
        provider_config={
            "url": "https://deepseek.test/v1",
            "api_key_env": "ASSISTANT_TEST_DEEPSEEK_KEY",
            "streaming": False,
        },
    )
    assert provider.capabilities.streaming is False
    events = [event async for event in provider.stream(_request())]
    await provider.aclose()

    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["stream"] is False
    assert "stream_options" not in payload
    assert [(event.delta, event.done) for event in events] == [("whole reply", True)]


async def test_stream_unauthorised_is_a_provider_error_without_the_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "Authentication Fails"}})

    provider = _provider(handler)
    try:
        with pytest.raises(ProviderError) as excinfo:
            _ = [event async for event in provider.stream(_request())]
    finally:
        await provider.aclose()

    assert "401" in str(excinfo.value)
    assert "test-key" not in str(excinfo.value)


async def test_stream_malformed_tool_arguments_raise_invalid_provider_response() -> (
    None
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=_sse(
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_abc",
                                        "function": {
                                            "name": "echo",
                                            "arguments": "{not json",
                                        },
                                    }
                                ]
                            },
                            "finish_reason": "tool_calls",
                        }
                    ]
                }
            ),
        )

    provider = _provider(handler)
    try:
        with pytest.raises(InvalidProviderResponse):
            _ = [event async for event in provider.stream(_request())]
    finally:
        await provider.aclose()


def test_missing_api_key_is_reported_at_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ASSISTANT_TEST_DEEPSEEK_KEY", raising=False)

    with pytest.raises(ConfigError) as excinfo:
        DeepseekLLMProvider(_settings())

    assert "ASSISTANT_TEST_DEEPSEEK_KEY" in str(excinfo.value)


async def test_environment_api_key_is_sent_as_a_bearer_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ASSISTANT_TEST_DEEPSEEK_KEY", "env-key")
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["authorization"] = request.headers.get("authorization")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    provider = DeepseekLLMProvider(_settings(), transport=httpx.MockTransport(handler))
    await provider.generate(LLMRequest(messages=[Message(role=Role.user, content="x")]))
    await provider.aclose()

    assert captured["authorization"] == "Bearer env-key"


async def test_unreachable_api_raises_provider_unavailable() -> None:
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


async def test_unauthorised_response_is_a_provider_error_without_the_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "Authentication Fails"}})

    provider = _provider(handler)
    try:
        with pytest.raises(ProviderError) as excinfo:
            await provider.generate(_request())
    finally:
        await provider.aclose()

    assert "401" in str(excinfo.value)
    assert "test-key" not in str(excinfo.value)


async def test_response_without_choices_raises_invalid_provider_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})

    provider = _provider(handler)
    try:
        with pytest.raises(InvalidProviderResponse):
            await provider.generate(_request())
    finally:
        await provider.aclose()


def test_invalid_provider_config_raises_config_error() -> None:
    with pytest.raises(ConfigError):
        DeepseekLLMProvider(
            _settings(api_key="test-key", provider_config={"timeout_seconds": "soon"})
        )


async def test_max_tokens_caps_the_output_not_the_context_window() -> None:
    """``max_tokens`` caps the reply; the window stays capability metadata."""

    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    provider = _provider(
        handler,
        provider_config={
            "url": "https://deepseek.test/v1",
            "api_key_env": "ASSISTANT_TEST_DEEPSEEK_KEY",
            "context_window": 8192,
        },
    )

    assert provider.capabilities.context_window == 8192
    await provider.generate(
        LLMRequest(
            messages=[Message(role=Role.user, content="x")],
            options=GenerationOptions(max_tokens=32),
        )
    )
    await provider.aclose()

    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["max_tokens"] == 32
    assert payload["temperature"] == 0.7
    assert "context_window" not in payload
    assert "num_ctx" not in payload
