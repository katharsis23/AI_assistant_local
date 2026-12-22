"""Gemini adapter: Interactions API payload, secrets and EC-02 errors.

The API key never comes from a committed file: it is read from ``llm.api_key``
or from the environment variable named in ``provider_config.api_key_env``
(EC-09). The real ``google-genai`` client is driven through an ``httpx``
``MockTransport`` injected via ``http_options.httpx_async_client``, so no
network, server or real API key is needed.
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
    InvalidRequest,
    ProviderError,
    ProviderTimeout,
    ProviderUnavailable,
)
from assistant.llm.gemini import GeminiConfig, GeminiLLMProvider, _http_options
from assistant.llm.protocol import LLMCapabilities, LLMProvider, LLMRequest
from assistant.models import (
    GenerationOptions,
    Message,
    Role,
    ToolCall,
    ToolSpec,
)
from assistant.registry import create_llm

Handler = Callable[[httpx.Request], httpx.Response]


def _settings(**llm: object) -> Settings:
    values: dict[str, object] = {
        "provider": "gemini",
        "model": "gemini-4-hydrogen",
        "api_key": None,
        "provider_config": {
            "base_url": "https://gemini.test",
            "api_version": "v1beta",
            "api_key_env": "ASSISTANT_TEST_GEMINI_KEY",
            "retry_attempts": 1,
        },
    }
    values.update(llm)
    return load_settings(llm=values)


def _provider(handler: Handler, **llm: object) -> GeminiLLMProvider:
    return GeminiLLMProvider(
        _settings(**{"api_key": "test-key", **llm}),
        transport=httpx.MockTransport(handler),
    )


def _request() -> LLMRequest:
    return LLMRequest(
        messages=[
            Message(role=Role.system, content="be nice"),
            Message(role=Role.system, content="be concise"),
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
        captured["api_key"] = request.headers.get("x-goog-api-key")
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "id": "interaction-1",
                "status": "completed",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [{"type": "text", "text": "hi there"}],
                    },
                    {
                        "type": "function_call",
                        "id": "call_abc",
                        "name": "echo",
                        "arguments": {"text": "hi"},
                    },
                ],
                "usage": {
                    "total_input_tokens": 20,
                    "total_output_tokens": 7,
                    "total_tokens": 27,
                },
            },
        )

    provider = _provider(handler)
    response = await provider.generate(_request())
    await provider.aclose()

    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert captured["url"] == "https://gemini.test/v1beta/interactions"
    assert captured["api_key"] == "test-key"
    assert payload["model"] == "gemini-4-hydrogen"
    assert payload["store"] is False
    assert payload["system_instruction"] == "be nice\n\nbe concise"
    assert payload["input"] == [
        {
            "type": "user_input",
            "content": [{"type": "text", "text": "Hello"}],
        }
    ]
    assert payload["tools"] == [
        {
            "type": "function",
            "name": "echo",
            "description": "Echo the given text.",
            "parameters": {"type": "object", "properties": {}},
        }
    ]
    assert payload["generation_config"] == {
        "temperature": 0.3,
        "top_p": 1.0,
        "max_output_tokens": 128,
        "stop_sequences": ["END"],
    }
    # Core-only fields and client-side options must never reach the vendor.
    assert "available_expressions" not in payload
    assert "context_window" not in payload
    assert "automatic_continuation" not in payload

    assert response.message.role is Role.assistant
    assert response.message.content == "hi there"
    assert response.message.tool_calls[0].id == "call_abc"
    assert response.message.tool_calls[0].name == "echo"
    assert response.message.tool_calls[0].arguments == {"text": "hi"}
    assert response.finish_reason == "tool_calls"
    assert response.usage is not None
    assert response.usage.prompt_tokens == 20
    assert response.usage.completion_tokens == 7
    assert response.usage.total_tokens == 27


async def test_tool_history_is_serialised_for_the_vendor() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [{"type": "text", "text": "done"}],
                    }
                ],
            },
        )

    provider = _provider(handler)
    await provider.generate(
        LLMRequest(
            messages=[
                Message(role=Role.user, content="run"),
                Message(
                    role=Role.assistant,
                    content="calling",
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
    assert payload["input"] == [
        {"type": "user_input", "content": [{"type": "text", "text": "run"}]},
        {"type": "model_output", "content": [{"type": "text", "text": "calling"}]},
        {
            "type": "function_call",
            "id": "call_abc",
            "name": "echo",
            "arguments": {"t": 1},
        },
        {
            "type": "function_result",
            "call_id": "call_abc",
            "name": "echo",
            "result": [{"type": "text", "text": "42"}],
        },
    ]
    assert "tools" not in payload
    assert "system_instruction" not in payload
    assert payload["generation_config"] == {"temperature": 0.7, "top_p": 1.0}


async def test_tool_result_without_a_call_id_is_rejected() -> None:
    provider = _provider(lambda request: httpx.Response(200, json={}))
    try:
        with pytest.raises(InvalidRequest):
            await provider.generate(
                LLMRequest(messages=[Message(role=Role.tool, content="42")])
            )
    finally:
        await provider.aclose()


def test_missing_api_key_is_reported_at_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ASSISTANT_TEST_GEMINI_KEY", raising=False)

    with pytest.raises(ConfigError) as excinfo:
        GeminiLLMProvider(_settings())

    assert "ASSISTANT_TEST_GEMINI_KEY" in str(excinfo.value)


async def test_environment_api_key_is_sent_to_the_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ASSISTANT_TEST_GEMINI_KEY", "env-key")
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["api_key"] = request.headers.get("x-goog-api-key")
        return httpx.Response(200, json={"status": "completed", "steps": []})

    provider = GeminiLLMProvider(_settings(), transport=httpx.MockTransport(handler))
    try:
        await provider.generate(
            LLMRequest(messages=[Message(role=Role.user, content="x")])
        )
    finally:
        await provider.aclose()

    assert captured["api_key"] == "env-key"


def test_invalid_provider_config_raises_config_error() -> None:
    with pytest.raises(ConfigError):
        GeminiLLMProvider(
            _settings(api_key="test-key", provider_config={"timeout_seconds": "soon"})
        )


def test_provider_config_is_injected_into_the_client_options() -> None:
    options = _http_options(
        GeminiConfig(
            base_url="https://gemini.test",
            api_version="v1beta",
            timeout_seconds=5.0,
            retry_attempts=3,
        ),
        None,
    )

    assert options.base_url == "https://gemini.test"
    assert options.api_version == "v1beta"
    assert options.timeout == 5000
    assert options.retry_options is not None
    assert options.retry_options.attempts == 3
    assert options.httpx_async_client is None


async def test_registry_builds_the_gemini_provider() -> None:
    provider = create_llm("gemini", LLM_REGISTRY, _settings(api_key="test-key"))
    try:
        assert isinstance(provider, GeminiLLMProvider)
    finally:
        await provider.aclose()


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


async def test_server_error_is_a_provider_error_without_retrying() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(
            500,
            json={
                "error": {
                    "code": 500,
                    "message": "boom",
                    "status": "INTERNAL",
                }
            },
        )

    provider = _provider(handler)
    try:
        with pytest.raises(ProviderError) as excinfo:
            await provider.generate(_request())
    finally:
        await provider.aclose()

    # ``retry_attempts: 1`` is injected into the client, so a 5xx is final.
    assert calls == [1]
    assert "500" in str(excinfo.value)


async def test_unauthorised_response_is_a_provider_error_without_the_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={
                "error": {
                    "code": 401,
                    "message": "bad key",
                    "status": "UNAUTHENTICATED",
                }
            },
        )

    provider = _provider(handler)
    try:
        with pytest.raises(ProviderError) as excinfo:
            await provider.generate(_request())
    finally:
        await provider.aclose()

    assert "401" in str(excinfo.value)
    assert "test-key" not in str(excinfo.value)


async def test_body_that_is_not_json_raises_invalid_provider_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="not json",
            headers={"content-type": "application/json"},
        )

    provider = _provider(handler)
    try:
        with pytest.raises(InvalidProviderResponse):
            await provider.generate(_request())
    finally:
        await provider.aclose()


async def test_failed_interaction_raises_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "failed",
                "steps": [],
                "errors": [{"message": "boom"}],
            },
        )

    provider = _provider(handler)
    try:
        with pytest.raises(ProviderError) as excinfo:
            await provider.generate(_request())
    finally:
        await provider.aclose()

    assert "failed" in str(excinfo.value)
    assert "boom" in str(excinfo.value)


async def test_interaction_without_a_status_raises_invalid_provider_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"steps": []})

    provider = _provider(handler)
    try:
        with pytest.raises(InvalidProviderResponse):
            await provider.generate(_request())
    finally:
        await provider.aclose()


async def test_incomplete_interaction_maps_to_length() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "incomplete",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [{"type": "text", "text": "cut"}],
                    }
                ],
            },
        )

    provider = _provider(handler)
    try:
        response = await provider.generate(_request())
    finally:
        await provider.aclose()

    assert response.finish_reason == "length"
    assert response.message.content == "cut"
    assert response.usage is None


async def test_store_can_be_enabled_by_configuration() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"status": "completed", "steps": []})

    provider = _provider(
        handler,
        provider_config={
            "base_url": "https://gemini.test",
            "api_version": "v1beta",
            "store": True,
        },
    )
    try:
        await provider.generate(
            LLMRequest(messages=[Message(role=Role.user, content="x")])
        )
    finally:
        await provider.aclose()

    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["store"] is True


async def test_max_tokens_caps_the_output_not_the_context_window() -> None:
    """``max_tokens`` caps the reply; the window stays capability metadata."""

    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"status": "completed", "steps": []})

    provider = _provider(
        handler,
        provider_config={
            "base_url": "https://gemini.test",
            "api_version": "v1beta",
            "api_key_env": "ASSISTANT_TEST_GEMINI_KEY",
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
    assert payload["generation_config"]["max_output_tokens"] == 32
    assert payload["generation_config"]["temperature"] == 0.7
    assert "context_window" not in payload
