"""DeepSeek adapter: one remote provider behind the LLM contract.

DeepSeek exposes an OpenAI-compatible ``/chat/completions`` endpoint; this
module is the only place that knows that payload shape. Everything vendor
specific is normalised into :class:`~assistant.llm.protocol.LLMRequest` /
``LLMResponse`` so the core stays transport- and vendor-neutral
(DEV_RULES rule 3).

The API key is never read from a committed file: it comes from
``llm.api_key`` or from the environment variable named by
``provider_config.api_key_env`` (EC-09). It is held as a ``SecretStr`` and never
appears in an error message.

Streaming is deferred (``TODO.md`` → Deferred); ``stream`` is always ``false``.
"""

from __future__ import annotations

import json
import os
from time import perf_counter
from typing import Any
from uuid import uuid4

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from assistant.config.settings import Settings
from assistant.errors import (
    ConfigError,
    InvalidProviderResponse,
    ProviderError,
    ProviderTimeout,
    ProviderUnavailable,
)
from assistant.llm.protocol import (
    LLMCapabilities,
    LLMProvider,
    LLMRequest,
    LLMResponse,
)
from assistant.logging import get_logger, preview
from assistant.models import (
    GenerationOptions,
    Message,
    Role,
    ToolCall,
    ToolSpec,
    Usage,
)

logger = get_logger("llm")


class DeepseekConfig(BaseModel):
    """Provider-specific settings from ``llm.provider_config``."""

    url: str = "https://api.deepseek.com/v1"
    api_key_env: str = "DEEPSEEK_API_KEY"
    timeout_seconds: float = 300.0
    # MVP: no capability probing, tool calling is declared by configuration.
    tool_calling: bool = True
    context_window: int | None = None


class DeepseekLLMProvider(LLMProvider):
    """Remote DeepSeek provider (non-streaming chat completions)."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Build the adapter; ``transport`` exists for contract tests only."""
        self._settings = settings
        try:
            self._config = DeepseekConfig.model_validate(
                dict(settings.llm.provider_config)
            )
        except ValidationError as exc:
            raise ConfigError(
                f"Invalid DeepSeek 'llm.provider_config': {exc}",
                code="invalid_config",
            ) from exc
        self._api_key = _api_key(settings, self._config)
        # The version prefix of the base URL is part of the endpoint path, so
        # the request URL is built explicitly instead of relying on urljoin.
        self._endpoint = f"{self._config.url.rstrip('/')}/chat/completions"
        self._client = httpx.AsyncClient(
            timeout=self._config.timeout_seconds,
            transport=transport,
        )

    @property
    def capabilities(self) -> LLMCapabilities:
        """Declared by configuration; nothing is probed over the network.

        ``structured_output`` stays ``false``: the adapter has no
        structured-output request path, so it never claims the capability.
        """
        return LLMCapabilities(
            tool_calling=self._config.tool_calling,
            structured_output=False,
            context_window=self._config.context_window,
        )

    async def generate(self, request: LLMRequest) -> LLMResponse:
        """Send one non-streaming chat completion and normalise the reply."""
        model = self._settings.llm.model
        started = perf_counter()
        logger.info(
            "request provider=deepseek model=%s messages=%d tools=%d",
            model,
            len(request.messages),
            len(request.tools),
        )
        last_user = next(
            (
                message.content
                for message in reversed(request.messages)
                if message.role is Role.user
            ),
            "",
        )
        logger.debug("prompt tail provider=deepseek: %s", preview(last_user))
        try:
            data = await self._post(_payload(model, request))
            response = _response(data)
        except Exception:
            logger.exception("request failed provider=deepseek model=%s", model)
            raise
        elapsed = (perf_counter() - started) * 1000
        logger.info(
            "response provider=deepseek model=%s finish=%s chars=%d tool_calls=%d "
            "duration_ms=%.0f",
            model,
            response.finish_reason,
            len(response.message.content),
            len(response.message.tool_calls),
            elapsed,
        )
        logger.debug("reply provider=deepseek: %s", preview(response.message.content))
        return response

    async def aclose(self) -> None:
        """Release pooled connections (idempotent)."""
        await self._client.aclose()

    async def _post(self, payload: dict[str, Any]) -> Any:
        """POST the payload, mapping every transport failure to EC-02 types."""
        headers = {"Authorization": f"Bearer {self._api_key.get_secret_value()}"}
        try:
            response = await self._client.post(
                self._endpoint, json=payload, headers=headers
            )
            response.raise_for_status()
            return response.json()
        except httpx.TimeoutException as exc:
            raise ProviderTimeout(
                f"DeepSeek at {self._config.url} did not answer in time: {exc}"
            ) from exc
        except httpx.HTTPStatusError as exc:
            # Never echo headers: they carry the API key.
            logger.warning("HTTP %d from DeepSeek", exc.response.status_code)
            logger.debug("error body from DeepSeek: %s", preview(exc.response.text))
            raise ProviderError(
                f"DeepSeek returned HTTP {exc.response.status_code}."
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderUnavailable(
                f"DeepSeek is unreachable at {self._config.url}: {exc}"
            ) from exc
        except ValueError as exc:
            raise InvalidProviderResponse(
                "DeepSeek returned a body that is not JSON."
            ) from exc


def _api_key(settings: Settings, config: DeepseekConfig) -> SecretStr:
    """Resolve the key from settings, then from the named env var (EC-09)."""
    if settings.llm.api_key is not None:
        return settings.llm.api_key
    value = os.getenv(config.api_key_env)
    if not value:
        raise ConfigError(
            "DeepSeek needs an API key: set 'llm.api_key' or the "
            f"{config.api_key_env} environment variable (EC-09)."
        )
    return SecretStr(value)


def _payload(model: str, request: LLMRequest) -> dict[str, Any]:
    """Translate a neutral request into a chat-completions payload."""
    payload: dict[str, Any] = {
        "model": model,
        "messages": [_message_payload(message) for message in request.messages],
        "stream": False,
        **_options_payload(request.options),
    }
    tools = [_tool_payload(tool) for tool in request.tools]
    if tools:
        payload["tools"] = tools
    return payload


def _message_payload(message: Message) -> dict[str, Any]:
    """Translate one neutral message.

    The vendor wants tool arguments as a JSON *string* and correlates a tool
    result by ``tool_call_id``, both of which the neutral model keeps.
    """
    payload: dict[str, Any] = {
        "role": message.role.value,
        "content": message.content,
    }
    if message.tool_calls:
        payload["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": json.dumps(call.arguments),
                },
            }
            for call in message.tool_calls
        ]
    if message.tool_call_id is not None:
        payload["tool_call_id"] = message.tool_call_id
    return payload


def _tool_payload(tool: ToolSpec) -> dict[str, Any]:
    """Translate one tool spec into the vendor's function schema."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters_schema,
        },
    }


def _options_payload(options: GenerationOptions) -> dict[str, Any]:
    """Forward model parameters only.

    ``GenerationOptions`` also carries core concerns such as
    ``available_expressions``; they must not leak into the vendor payload.
    """
    payload: dict[str, Any] = {
        "temperature": options.temperature,
        "top_p": options.top_p,
    }
    if options.max_tokens is not None:
        payload["max_tokens"] = options.max_tokens
    if options.stop:
        payload["stop"] = list(options.stop)
    return payload


def _response(data: Any) -> LLMResponse:
    """Normalise the first choice, rejecting shapes the contract cannot express."""
    if not isinstance(data, dict):
        raise InvalidProviderResponse("DeepSeek returned JSON that is not an object.")
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise InvalidProviderResponse("DeepSeek response contains no choices.")
    choice = choices[0]
    if not isinstance(choice, dict):
        raise InvalidProviderResponse("DeepSeek returned a malformed choice.")
    raw = choice.get("message")
    if not isinstance(raw, dict):
        raise InvalidProviderResponse("DeepSeek choice is missing a 'message' object.")
    content = raw.get("content")
    return LLMResponse(
        message=Message(
            role=Role.assistant,
            content=content if isinstance(content, str) else "",
            tool_calls=_tool_calls(raw.get("tool_calls")),
        ),
        finish_reason=_finish_reason(choice.get("finish_reason")),
        usage=_usage(data.get("usage")),
    )


def _tool_calls(raw: Any) -> list[ToolCall]:
    """Translate ``message.tool_calls`` into neutral :class:`ToolCall` values."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise InvalidProviderResponse(
            "DeepSeek returned 'tool_calls' that is not a list."
        )
    calls: list[ToolCall] = []
    for item in raw:
        function = item.get("function") if isinstance(item, dict) else None
        if not isinstance(function, dict) or not isinstance(function.get("name"), str):
            raise InvalidProviderResponse("DeepSeek returned a malformed tool call.")
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError as exc:
                raise InvalidProviderResponse(
                    "DeepSeek returned tool arguments that are not JSON."
                ) from exc
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise InvalidProviderResponse(
                "DeepSeek returned tool arguments that are not an object."
            )
        calls.append(
            ToolCall(
                id=_tool_call_id(item.get("id")),
                name=function["name"],
                arguments=arguments,
            )
        )
    return calls


def _tool_call_id(raw: Any) -> str:
    """Keep the vendor id when present; the core still needs a stable one."""
    return raw if isinstance(raw, str) and raw else f"call_{uuid4().hex}"


def _finish_reason(raw: Any) -> str:
    """Map ``stop``/``length``/``tool_calls`` to the neutral field."""
    return raw if isinstance(raw, str) and raw else "stop"


def _usage(raw: Any) -> Usage | None:
    """Map the vendor's token counters; ``None`` when none are reported."""
    if not isinstance(raw, dict):
        return None
    prompt = _optional_int(raw.get("prompt_tokens"))
    completion = _optional_int(raw.get("completion_tokens"))
    total = _optional_int(raw.get("total_tokens"))
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    if prompt is None and completion is None and total is None:
        return None
    return Usage(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
    )


def _optional_int(value: Any) -> int | None:
    """Accept the integer counters only; ignore anything else."""
    return value if isinstance(value, int) else None
