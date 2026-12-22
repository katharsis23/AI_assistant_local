"""llama.cpp adapter: OpenAI-compatible payload, tool shapes and EC-02 errors.

The transport is replaced with ``httpx.MockTransport``; no ``llama-server``
process is needed. The documented llama.cpp tool-call shape (flat
``{"name", "arguments"}`` with ``finish_reason: "tool"``) and the OpenAI shape
are both covered, and the neutral system blocks are checked to arrive folded
into one leading ``system`` message (strict Jinja templates reject any other
position with HTTP 500).
"""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from assistant.bootstrap import LLM_REGISTRY
from assistant.config.settings import Settings, load_settings
from assistant.errors import (
    ConfigError,
    InvalidProviderResponse,
    ProviderError,
    ProviderTimeout,
    ProviderUnavailable,
)
from assistant.llm.llama_cpp import LlamaCppProvider
from assistant.llm.protocol import LLMCapabilities, LLMProvider, LLMRequest
from assistant.models import GenerationOptions, Message, Role, ToolCall, ToolSpec
from assistant.registry import create_llm

Handler = Callable[[httpx.Request], httpx.Response]


def _settings(**llm: object) -> Settings:
    values: dict[str, object] = {
        "provider": "llama_cpp",
        "model": "local-model",
        "api_key": None,
        "provider_config": {"url": "http://llama.test:11435"},
    }
    values.update(llm)
    return load_settings(llm=values)


def _provider(handler: Handler, **llm: object) -> LlamaCppProvider:
    return LlamaCppProvider(
        _settings(**llm),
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
    assert provider.capabilities.structured_output is False


async def test_generate_normalises_request_and_response() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("authorization")
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "model": "local-model",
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
    assert captured["url"] == "http://llama.test:11435/v1/chat/completions"
    assert captured["authorization"] is None
    assert payload["model"] == "local-model"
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
    assert payload["top_p"] == 1.0
    assert payload["max_tokens"] == 128
    assert payload["stop"] == ["END"]
    # A core concern must never reach the vendor payload.
    assert "available_expressions" not in payload
    assert "context_window" not in payload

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


async def test_system_blocks_are_merged_into_one_leading_system_message() -> None:
    """Strict llama.cpp templates reject any ``system`` message but the first.

    The core emits several system blocks on purpose (B1 core rules + persona,
    B4 few-shot, EC-13 recalled background data, which can even follow
    history). A Qwen3-style Jinja template answers
    ``System message must be at the beginning.`` with HTTP 500 for them, so the
    adapter folds their content, in order, into one leading ``system`` message
    and leaves every other message in place.
    """
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    provider = _provider(handler)
    try:
        await provider.generate(
            LLMRequest(
                messages=[
                    Message(role=Role.system, content="core rules"),
                    Message(role=Role.system, content="persona voice"),
                    Message(role=Role.system, content="few-shot examples"),
                    Message(role=Role.user, content="Hello"),
                    Message(
                        role=Role.assistant,
                        content="",
                        tool_calls=[ToolCall(id="call_abc", name="echo", arguments={})],
                    ),
                    Message(role=Role.tool, content="42", tool_call_id="call_abc"),
                    Message(role=Role.system, content="recalled facts"),
                    Message(role=Role.user, content="And now?"),
                ]
            )
        )
    finally:
        await provider.aclose()

    payload = captured["payload"]
    assert isinstance(payload, dict)
    messages = payload["messages"]
    assert [message["role"] for message in messages] == [
        "system",
        "user",
        "assistant",
        "tool",
        "user",
    ]
    assert messages[0] == {
        "role": "system",
        "content": (
            "core rules\n\npersona voice\n\nfew-shot examples\n\nrecalled facts"
        ),
    }
    assert messages[1] == {"role": "user", "content": "Hello"}
    assert messages[2]["tool_calls"][0]["function"]["name"] == "echo"
    assert messages[3] == {"role": "tool", "content": "42", "tool_call_id": "call_abc"}
    assert messages[4] == {"role": "user", "content": "And now?"}


async def test_blank_system_blocks_are_not_sent() -> None:
    """A blank system block carries nothing and is dropped instead of merged."""

    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    provider = _provider(handler)
    try:
        await provider.generate(
            LLMRequest(
                messages=[
                    Message(role=Role.system, content="   "),
                    Message(role=Role.user, content="Hi"),
                ]
            )
        )
    finally:
        await provider.aclose()

    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["messages"] == [{"role": "user", "content": "Hi"}]


async def test_documented_llama_cpp_tool_call_shape_is_accepted() -> None:
    """The llama.cpp docs emit a flat tool call and ``finish_reason: tool``."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "name": "echo",
                                    "arguments": '{"text": "hi"}',
                                }
                            ],
                        },
                        "finish_reason": "tool",
                    }
                ]
            },
        )

    provider = _provider(handler)
    try:
        response = await provider.generate(_request())
    finally:
        await provider.aclose()

    assert response.message.content == ""
    assert response.finish_reason == "tool_calls"
    assert response.message.tool_calls[0].id.startswith("call_")
    assert response.message.tool_calls[0].name == "echo"
    assert response.message.tool_calls[0].arguments == {"text": "hi"}
    assert response.usage is None


async def test_response_without_choices_raises_invalid_provider_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})

    provider = _provider(handler)
    try:
        with pytest.raises(InvalidProviderResponse):
            await provider.generate(_request())
    finally:
        await provider.aclose()


async def test_tool_arguments_that_are_not_json_raise_invalid_provider_response() -> (
    None
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_abc",
                                    "function": {
                                        "name": "echo",
                                        "arguments": "not json",
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ]
            },
        )

    provider = _provider(handler)
    try:
        with pytest.raises(InvalidProviderResponse):
            await provider.generate(_request())
    finally:
        await provider.aclose()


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


async def test_server_error_is_a_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"message": "loading model"}})

    provider = _provider(handler)
    try:
        with pytest.raises(ProviderError) as excinfo:
            await provider.generate(_request())
    finally:
        await provider.aclose()

    assert "503" in str(excinfo.value)
    # The server's own message is what makes a 400 (e.g. model not found or
    # exceeded_context_size) diagnosable from the raised error.
    assert "loading model" in str(excinfo.value)


async def test_non_json_error_body_keeps_the_status_only() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="<html>boom</html>")

    provider = _provider(handler)
    try:
        with pytest.raises(ProviderError) as excinfo:
            await provider.generate(_request())
    finally:
        await provider.aclose()

    assert str(excinfo.value) == "llama.cpp returned HTTP 500."
    assert "boom" not in str(excinfo.value)


async def test_string_error_field_is_surfaced() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, json={"error": "the request exceeds the available context size"}
        )

    provider = _provider(handler)
    try:
        with pytest.raises(ProviderError) as excinfo:
            await provider.generate(_request())
    finally:
        await provider.aclose()

    message = str(excinfo.value)
    assert message.startswith("llama.cpp returned HTTP 400: ")
    assert "exceeds the available context size" in message


async def test_body_that_is_not_json_raises_invalid_provider_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    provider = _provider(handler)
    try:
        with pytest.raises(InvalidProviderResponse):
            await provider.generate(_request())
    finally:
        await provider.aclose()


def test_invalid_provider_config_raises_config_error() -> None:
    with pytest.raises(ConfigError):
        LlamaCppProvider(
            _settings(
                provider_config={
                    "url": "http://llama.test:11435",
                    "timeout_seconds": "soon",
                }
            )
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
            "url": "http://llama.test:11435",
            "context_window": 8192,
        },
    )

    assert provider.capabilities.context_window == 8192
    try:
        await provider.generate(
            LLMRequest(
                messages=[Message(role=Role.user, content="x")],
                options=GenerationOptions(max_tokens=32),
            )
        )
    finally:
        await provider.aclose()

    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["max_tokens"] == 32
    assert payload["temperature"] == 0.7
    assert "context_window" not in payload
    assert "n_ctx" not in payload


async def test_registry_builds_the_llama_cpp_provider() -> None:
    provider = create_llm("llama_cpp", LLM_REGISTRY, _settings())
    try:
        assert isinstance(provider, LlamaCppProvider)
    finally:
        await provider.aclose()
