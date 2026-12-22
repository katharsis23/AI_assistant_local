"""Local llama.cpp server adapter behind the LLM contract.

``llama-server`` exposes an OpenAI-compatible ``/v1/chat/completions`` route
(https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md);
this module is the only place that knows its payload shape. Role-based
messages and tool specs are translated on the way out and the reply is
normalised into :class:`~assistant.llm.protocol.LLMResponse` on the way in, so
no vendor payload reaches the core (DEV_RULES rule 3).

``llama-server`` renders the model's own Jinja chat template, and strict
templates (Qwen3-style, for one) reject any ``system`` message that is not the
first one with ``System message must be at the beginning.`` — an HTTP 500 for
the whole turn. The core emits several ``system`` blocks on purpose (core
rules, persona character, few-shot examples and recalled background data, the
latter sometimes after history), so their content is folded, in order, into a
single leading ``system`` message.

The server is local and usually unauthenticated. Everything that belongs to how
``llama-server`` is launched (``--ctx-size``, ``--threads``, ``--batch-size``)
stays on the command line; per-request sampling comes from ``llm.options``
(``GenerationOptions``), so sampling values are declared in one place (A4,
B2). Tool calling needs a tool-capable chat template, which the server only
enables with ``--jinja`` (https://github.com/ggml-org/llama.cpp/blob/master/
docs/function-calling.md); set ``provider_config.tool_calling`` to ``false``
when the server runs without it.

Transport failures become the typed :class:`~assistant.errors.ProviderError`
subclasses from EC-02. Streaming is deferred (``TODO.md`` -> Deferred);
``stream`` is always ``false``.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from time import perf_counter
from typing import Any
from uuid import uuid4

import httpx
from pydantic import BaseModel, Field, ValidationError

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


class LlamaCppConfig(BaseModel):
    """Provider-specific settings from ``llm.provider_config``."""

    # ``llama-server --port 11435``; next to Ollama's 11434 by convention.
    url: str = "http://localhost:11435"
    timeout_seconds: float = Field(default=300.0, gt=0.0)
    # MVP: no capability probing, tool calling is declared by configuration.
    # llama-server needs ``--jinja`` for a tool-capable chat template.
    tool_calling: bool = True
    context_window: int | None = Field(default=None, ge=1)


class LlamaCppProvider(LLMProvider):
    """Local llama.cpp provider (non-streaming ``/v1/chat/completions``)."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Build the adapter; ``transport`` exists for contract tests only."""
        self._settings = settings
        try:
            self._config = LlamaCppConfig.model_validate(
                dict(settings.llm.provider_config)
            )
        except ValidationError as exc:
            raise ConfigError(
                f"Invalid llama.cpp 'llm.provider_config': {exc}",
                code="invalid_config",
            ) from exc
        # The version prefix is part of the route path, so the URL is built
        # explicitly instead of relying on urljoin.
        self._endpoint = f"{self._config.url.rstrip('/')}/v1/chat/completions"
        self._client = httpx.AsyncClient(
            timeout=self._config.timeout_seconds,
            transport=transport,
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
        """Send one non-streaming chat completion and normalise the reply."""
        model = self._settings.llm.model
        started = perf_counter()
        logger.info(
            "request provider=llama_cpp model=%s messages=%d tools=%d",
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
        logger.debug("prompt tail provider=llama_cpp: %s", preview(last_user))
        try:
            data = await self._post(_payload(model, request))
            response = _response(data)
        except Exception:
            logger.exception("request failed provider=llama_cpp model=%s", model)
            raise
        elapsed = (perf_counter() - started) * 1000
        logger.info(
            "response provider=llama_cpp model=%s finish=%s chars=%d tool_calls=%d "
            "duration_ms=%.0f",
            model,
            response.finish_reason,
            len(response.message.content),
            len(response.message.tool_calls),
            elapsed,
        )
        logger.debug("reply provider=llama_cpp: %s", preview(response.message.content))
        return response

    async def aclose(self) -> None:
        """Release pooled connections (idempotent)."""
        await self._client.aclose()

    async def _post(self, payload: dict[str, Any]) -> Any:
        """POST the payload, mapping every transport failure to EC-02 types."""
        try:
            response = await self._client.post(self._endpoint, json=payload)
            response.raise_for_status()
            return response.json()
        except httpx.TimeoutException as exc:
            raise ProviderTimeout(
                f"llama.cpp at {self._config.url} did not answer in time: {exc}"
            ) from exc
        except httpx.HTTPStatusError as exc:
            logger.warning("HTTP %d from llama.cpp", exc.response.status_code)
            logger.debug("error body from llama.cpp: %s", preview(exc.response.text))
            detail = _error_message(exc.response)
            suffix = f": {detail}" if detail else "."
            raise ProviderError(
                f"llama.cpp returned HTTP {exc.response.status_code}{suffix}"
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderUnavailable(
                f"llama.cpp is unreachable at {self._config.url}: {exc}"
            ) from exc
        except ValueError as exc:
            raise InvalidProviderResponse(
                "llama.cpp returned a body that is not JSON."
            ) from exc


def _error_message(response: httpx.Response) -> str | None:
    """Return the server's own error text when it sends the documented shape.

    ``llama-server`` reports failures as ``{"error": {"code", "message",
    "type"}}`` (or a plain string ``error``). Surfacing that message is what
    makes a 400 such as ``model 'loyal-6b' not found`` or
    ``exceeded_context_size`` diagnosable from the ``ProviderError`` alone;
    other bodies (HTML, truncated prose) are not echoed, only this field.
    """
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    error = body.get("error")
    message = error.get("message") if isinstance(error, dict) else error
    if not isinstance(message, str) or not message.strip():
        return None
    return preview(message.strip(), limit=200)


def _payload(model: str, request: LLMRequest) -> dict[str, Any]:
    """Translate a neutral request into a chat-completions payload."""
    payload: dict[str, Any] = {
        "model": model,
        "messages": _messages_payload(request.messages),
        "stream": False,
        **_options_payload(request.options),
    }
    tools = [_tool_payload(tool) for tool in request.tools]
    if tools:
        payload["tools"] = tools
    return payload


def _messages_payload(messages: Sequence[Message]) -> list[dict[str, Any]]:
    """Translate the neutral messages, folding every system block into one.

    The core emits several ``system`` blocks on purpose (core rules, persona
    character, few-shot examples, recalled background data; the memory blocks
    can even follow history). ``llama-server`` renders the model's own Jinja
    chat template, and a strict template raises ``System message must be at
    the beginning.`` for any ``system`` message that is not the first one,
    turning the whole request into an HTTP 500. The blocks are therefore
    concatenated, in order, into one leading ``system`` message; every other
    message keeps its order and shape.
    """
    system_parts = [
        message.content for message in messages if message.role is Role.system
    ]
    payloads = [
        _message_payload(message)
        for message in messages
        if message.role is not Role.system
    ]
    content = "\n\n".join(part for part in system_parts if part.strip())
    if not content:
        return payloads
    return [{"role": Role.system.value, "content": content}, *payloads]


def _message_payload(message: Message) -> dict[str, Any]:
    """Translate one neutral message.

    The endpoint follows the OpenAI schema: tool arguments travel as a JSON
    *string* and a tool result is correlated by ``tool_call_id``.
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
    """Translate one tool spec into the OpenAI function schema.

    llama.cpp enables the route only when the server runs with ``--jinja``;
    the declaration itself matches the OpenAI ``tools`` shape.
    """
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
    ``max_tokens`` is mapped to the OpenAI ``max_tokens`` field, which
    ``llama-server`` turns into ``n_predict``.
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
        raise InvalidProviderResponse("llama.cpp returned JSON that is not an object.")
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise InvalidProviderResponse("llama.cpp response contains no choices.")
    choice = choices[0]
    if not isinstance(choice, dict):
        raise InvalidProviderResponse("llama.cpp returned a malformed choice.")
    raw = choice.get("message")
    if not isinstance(raw, dict):
        raise InvalidProviderResponse("llama.cpp choice is missing a 'message' object.")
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
    """Translate ``message.tool_calls`` into neutral :class:`ToolCall` values.

    ``llama-server`` emits the OpenAI shape (``{"id", "function": {"name",
    "arguments"}}``) and older builds emit a flat ``{"name", "arguments"}``
    without an id (https://github.com/ggml-org/llama.cpp/blob/master/
    docs/function-calling.md); both are accepted.
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise InvalidProviderResponse(
            "llama.cpp returned 'tool_calls' that is not a list."
        )
    calls: list[ToolCall] = []
    for item in raw:
        if not isinstance(item, dict):
            raise InvalidProviderResponse("llama.cpp returned a malformed tool call.")
        function = item.get("function")
        source = function if isinstance(function, dict) else item
        name = source.get("name")
        if not isinstance(name, str) or not name:
            raise InvalidProviderResponse("llama.cpp returned a malformed tool call.")
        arguments = source.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError as exc:
                raise InvalidProviderResponse(
                    "llama.cpp returned tool arguments that are not JSON."
                ) from exc
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise InvalidProviderResponse(
                "llama.cpp returned tool arguments that are not an object."
            )
        calls.append(
            ToolCall(
                id=_tool_call_id(item.get("id")),
                name=name,
                arguments=arguments,
            )
        )
    return calls


def _tool_call_id(raw: Any) -> str:
    """Keep the vendor id when present; the core still needs a stable one."""
    return raw if isinstance(raw, str) and raw else f"call_{uuid4().hex}"


def _finish_reason(raw: Any) -> str:
    """Map llama.cpp's finish reasons to the neutral field."""
    if not isinstance(raw, str) or not raw:
        return "stop"
    # The documented tool-call example uses ``tool`` instead of ``tool_calls``.
    if raw == "tool":
        return "tool_calls"
    return raw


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
