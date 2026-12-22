"""Gemini adapter: Google GenAI Interactions API behind the LLM contract.

The Interactions API is the SDK's documented text-generation surface
(``client.aio.interactions.create``). This module is the only place that knows
its payload shape: role-based messages become ``user_input`` / ``model_output``
/ ``function_call`` / ``function_result`` steps, system prompts become
``system_instruction``, and the reply is normalised into
:class:`~assistant.llm.protocol.LLMResponse` (DEV_RULES rule 3).

The API key is never read from a committed file: it comes from ``llm.api_key``
or from the environment variable named by ``provider_config.api_key_env``
(EC-09). It is held as a ``SecretStr`` and never appears in an error message.

Client wiring (``base_url``, ``api_version``, ``timeout_seconds`` and
``retry_attempts``) is injected into ``genai.Client(http_options=...)``. The
call is stateless by default (``store=False``) because the provider contract
always sends the full history. Streaming is deferred (``TODO.md`` -> Deferred);
the request is non-streaming.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from time import perf_counter
from typing import Any
from uuid import uuid4

import httpx
from google import genai

# The Interactions resource raises these error classes but does not re-export
# them from ``google.genai.errors``; they live in this private module. Importing
# them is the only typed way to tell timeout, connection, status and validation
# failures apart (EC-02).
from google.genai import _interactions_errors as gemini_errors
from google.genai import errors as genai_errors
from google.genai import interactions as gemini_interactions
from google.genai import types as genai_types
from pydantic import BaseModel, Field, SecretStr, ValidationError

from assistant.config.settings import Settings
from assistant.errors import (
    ConfigError,
    InvalidProviderResponse,
    InvalidRequest,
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

#: Interaction statuses that mean the provider could not finish the request.
_FAILED_STATUSES = frozenset({"failed", "cancelled"})


class GeminiConfig(BaseModel):
    """Provider-specific settings from ``llm.provider_config``.

    The client keys map onto ``google.genai.types.HttpOptions``:
    ``base_url`` and ``api_version`` keep their names, ``timeout_seconds``
    becomes ``timeout`` (milliseconds) and ``retry_attempts`` becomes
    ``retry_options.attempts``. The request keys shape every call: ``store``
    keeps the interaction server-side (off by default, EC-09) and
    ``automatic_continuation`` lets the SDK resume a long decode.
    """

    base_url: str | None = None
    api_version: str | None = None
    timeout_seconds: float = Field(default=300.0, gt=0.0)
    retry_attempts: int | None = Field(default=None, ge=1)
    api_key_env: str = "GEMINI_API_KEY"
    store: bool = False
    automatic_continuation: bool = True
    # MVP: no capability probing, tool calling is declared by configuration.
    tool_calling: bool = True
    context_window: int | None = Field(default=None, ge=1)


class GeminiLLMProvider(LLMProvider):
    """Remote Gemini provider (non-streaming Interactions API)."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Build the adapter; ``transport`` exists for contract tests only."""
        self._settings = settings
        try:
            self._config = GeminiConfig.model_validate(
                dict(settings.llm.provider_config)
            )
        except ValidationError as exc:
            raise ConfigError(
                f"Invalid Gemini 'llm.provider_config': {exc}",
                code="invalid_config",
            ) from exc
        self._api_key = _api_key(settings, self._config)
        self._transport_client = (
            httpx.AsyncClient(transport=transport) if transport is not None else None
        )
        self._client = genai.Client(
            api_key=self._api_key.get_secret_value(),
            http_options=_http_options(self._config, self._transport_client),
        )

    @property
    def capabilities(self) -> LLMCapabilities:
        """Declared by configuration; nothing is probed over the network."""
        return LLMCapabilities(
            tool_calling=self._config.tool_calling,
            structured_output=False,
            context_window=self._config.context_window,
        )

    async def generate(self, request: LLMRequest) -> LLMResponse:
        """Send one non-streaming interaction and normalise the reply."""
        model = self._settings.llm.model
        started = perf_counter()
        logger.info(
            "request provider=gemini model=%s messages=%d tools=%d",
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
        logger.debug("prompt tail provider=gemini: %s", preview(last_user))
        try:
            response = await self._create(model, request)
        except Exception:
            logger.exception("request failed provider=gemini model=%s", model)
            raise
        elapsed = (perf_counter() - started) * 1000
        logger.info(
            "response provider=gemini model=%s finish=%s chars=%d tool_calls=%d "
            "duration_ms=%.0f",
            model,
            response.finish_reason,
            len(response.message.content),
            len(response.message.tool_calls),
            elapsed,
        )
        logger.debug("reply provider=gemini: %s", preview(response.message.content))
        return response

    async def aclose(self) -> None:
        """Release the SDK client and the test transport client (idempotent)."""
        await self._client.aio.aclose()
        if self._transport_client is not None:
            await self._transport_client.aclose()

    async def _create(self, model: str, request: LLMRequest) -> LLMResponse:
        """Call the Interactions API, mapping every failure to EC-02 types."""
        payload = _payload(
            model,
            request,
            store=self._config.store,
            automatic_continuation=self._config.automatic_continuation,
        )
        try:
            interaction = await self._client.aio.interactions.create(**payload)
        except Exception as exc:
            raise _provider_error(exc) from exc
        return _response(interaction)


def _http_options(
    config: GeminiConfig, transport_client: httpx.AsyncClient | None
) -> genai_types.HttpOptions:
    """Inject the provider settings into the SDK client options."""
    retry = (
        genai_types.HttpRetryOptions(attempts=config.retry_attempts)
        if config.retry_attempts is not None
        else None
    )
    return genai_types.HttpOptions(
        base_url=config.base_url,
        api_version=config.api_version,
        timeout=int(config.timeout_seconds * 1000),
        retry_options=retry,
        httpx_async_client=transport_client,
    )


def _api_key(settings: Settings, config: GeminiConfig) -> SecretStr:
    """Resolve the key from settings, then from the named env var (EC-09)."""
    if settings.llm.api_key is not None:
        return settings.llm.api_key
    value = os.getenv(config.api_key_env)
    if not value:
        raise ConfigError(
            "Gemini needs an API key: set 'llm.api_key' or the "
            f"{config.api_key_env} environment variable (EC-09)."
        )
    return SecretStr(value)


def _payload(
    model: str,
    request: LLMRequest,
    *,
    store: bool,
    automatic_continuation: bool,
) -> dict[str, Any]:
    """Translate a neutral request into an Interactions API call."""
    system_instruction, steps = _input_payload(request.messages)
    payload: dict[str, Any] = {
        "model": model,
        "input": steps,
        "store": store,
        "automatic_continuation": automatic_continuation,
        "generation_config": _generation_config(request.options),
    }
    if system_instruction is not None:
        payload["system_instruction"] = system_instruction
    tools = [_tool_payload(tool) for tool in request.tools]
    if tools:
        payload["tools"] = tools
    return payload


def _input_payload(
    messages: Sequence[Message],
) -> tuple[str | None, list[dict[str, Any]]]:
    """Translate neutral messages into ``system_instruction`` plus steps.

    The Interactions API carries system prompts out of band, so leading system
    messages are joined in order. A system message after conversation steps
    (never produced by the core) becomes a ``system_input`` step instead of
    being moved ahead of the history.
    """
    instructions: list[str] = []
    steps: list[dict[str, Any]] = []
    tool_names: dict[str, str] = {}
    for message in messages:
        if message.role is Role.system:
            if steps:
                steps.append(_text_step("system_input", message.content))
            else:
                instructions.append(message.content)
        elif message.role is Role.user:
            steps.append(_text_step("user_input", message.content))
        elif message.role is Role.assistant:
            if message.content:
                steps.append(_text_step("model_output", message.content))
            for call in message.tool_calls:
                tool_names[call.id] = call.name
                steps.append(
                    {
                        "type": "function_call",
                        "id": call.id,
                        "name": call.name,
                        "arguments": call.arguments,
                    }
                )
        else:
            steps.append(_tool_result_step(message, tool_names))
    instruction = "\n\n".join(part for part in instructions if part) or None
    return instruction, steps


def _text_step(kind: str, content: str) -> dict[str, Any]:
    """Build one text-bearing input step."""
    return {"type": kind, "content": [{"type": "text", "text": content}]}


def _tool_result_step(message: Message, names: Mapping[str, str]) -> dict[str, Any]:
    """Translate one ``Role.tool`` message into a ``function_result`` step.

    The neutral tool message has no tool name, so it is recovered from the
    matching ``function_call`` in the same request when possible.
    """
    if message.tool_call_id is None:
        raise InvalidRequest("A Gemini tool result message needs a tool_call_id.")
    step: dict[str, Any] = {
        "type": "function_result",
        "call_id": message.tool_call_id,
        "result": [{"type": "text", "text": message.content}],
    }
    name = names.get(message.tool_call_id)
    if name is not None:
        step["name"] = name
    return step


def _tool_payload(tool: ToolSpec) -> dict[str, Any]:
    """Translate one tool spec into the Interactions function declaration."""
    return {
        "type": "function",
        "name": tool.name,
        "description": tool.description,
        "parameters": tool.parameters_schema,
    }


def _generation_config(options: GenerationOptions) -> dict[str, Any]:
    """Forward model parameters only.

    ``GenerationOptions`` also carries core concerns such as
    ``available_expressions``; they must not leak into the vendor payload.
    """
    config: dict[str, Any] = {
        "temperature": options.temperature,
        "top_p": options.top_p,
    }
    if options.max_tokens is not None:
        config["max_output_tokens"] = options.max_tokens
    if options.stop:
        config["stop_sequences"] = list(options.stop)
    return config


def _response(interaction: Any) -> LLMResponse:
    """Normalise an interaction, rejecting shapes the contract cannot express."""
    if not isinstance(interaction, gemini_interactions.Interaction):
        raise InvalidProviderResponse(
            "Gemini returned a streaming or unexpected interaction object."
        )
    # The SDK parses non-streaming JSON leniently, so a malformed body can
    # arrive as a partially built Interaction; check the fields we rely on
    # instead of letting an AttributeError escape (EC-02).
    status = getattr(interaction, "status", None)
    if not isinstance(status, str) or not status:
        raise InvalidProviderResponse("Gemini interaction is missing a status.")
    if status in _FAILED_STATUSES:
        detail = "; ".join(
            error.message
            for error in getattr(interaction, "errors", None) or []
            if getattr(error, "message", None)
        )
        suffix = f": {detail}" if detail else "."
        raise ProviderError(f"Gemini interaction {status}{suffix}")
    steps = getattr(interaction, "steps", None)
    if steps is not None and not isinstance(steps, list):
        raise InvalidProviderResponse("Gemini returned 'steps' that is not a list.")
    tool_calls = _tool_calls(steps or [])
    output_text = getattr(interaction, "output_text", None)
    return LLMResponse(
        message=Message(
            role=Role.assistant,
            content=output_text if isinstance(output_text, str) else "",
            tool_calls=tool_calls,
        ),
        finish_reason=_finish_reason(status, tool_calls),
        usage=_usage(getattr(interaction, "usage", None)),
    )


def _tool_calls(steps: Sequence[Any]) -> list[ToolCall]:
    """Translate ``function_call`` steps into neutral :class:`ToolCall` values."""
    calls: list[ToolCall] = []
    for step in steps:
        if not hasattr(step, "type"):
            raise InvalidProviderResponse("Gemini returned a malformed step.")
        if not isinstance(step, gemini_interactions.FunctionCallStep):
            continue
        calls.append(
            ToolCall(
                id=step.id or f"call_{uuid4().hex}",
                name=step.name,
                arguments=dict(step.arguments),
            )
        )
    return calls


def _finish_reason(status: str, tool_calls: Sequence[ToolCall]) -> str:
    """Map an interaction status to the neutral finish reason."""
    if status == "incomplete":
        return "length"
    if status in {"completed", "requires_action"}:
        return "tool_calls" if tool_calls else "stop"
    return status


def _usage(raw: Any) -> Usage | None:
    """Map the interaction token counters; ``None`` when none are reported."""
    if not isinstance(raw, gemini_interactions.Usage):
        return None
    prompt = raw.total_input_tokens
    completion = raw.total_output_tokens
    total = raw.total_tokens
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    if prompt is None and completion is None and total is None:
        return None
    return Usage(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
    )


def _provider_error(exc: Exception) -> ProviderError:
    """Map SDK and transport failures to the EC-02 types (never a key)."""
    if isinstance(exc, httpx.TimeoutException):
        return ProviderTimeout(f"Gemini did not answer in time: {exc}")
    if isinstance(exc, httpx.HTTPStatusError):
        logger.warning("HTTP %d from Gemini", exc.response.status_code)
        logger.debug("error body from Gemini: %s", preview(exc.response.text))
        return ProviderError(f"Gemini returned HTTP {exc.response.status_code}.")
    if isinstance(exc, httpx.HTTPError):
        return ProviderUnavailable(f"Gemini is unreachable: {exc}")
    if isinstance(exc, gemini_errors.APITimeoutError):
        return ProviderTimeout(f"Gemini did not answer in time: {exc}")
    if isinstance(exc, gemini_errors.APIConnectionError):
        return ProviderUnavailable(f"Gemini is unreachable: {exc}")
    if isinstance(exc, gemini_errors.APIResponseValidationError):
        return InvalidProviderResponse(
            "Gemini returned a body that is not a valid interaction."
        )
    if isinstance(exc, gemini_errors.APIError):
        status = exc.status_code
        logger.warning("HTTP %s from Gemini", status)
        logger.debug("error body from Gemini: %s", preview(exc.body))
        if isinstance(status, int) and status >= 400:
            return ProviderError(f"Gemini returned HTTP {status}.")
        return ProviderError(f"Gemini request failed: {exc}")
    if isinstance(exc, genai_errors.APIError):
        logger.warning("HTTP %s from Gemini", exc.code)
        return ProviderError(f"Gemini returned HTTP {exc.code}.")
    return ProviderError(f"Gemini request failed: {type(exc).__name__}: {exc}")
