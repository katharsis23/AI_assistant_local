"""Local Ollama adapter (``CLASS_DIAGRAM.md`` §12 step 1b).

Ollama is reached over its JSON HTTP API; this module is the only place in the
project that knows its payload shape. Messages, tool specs and generation
options are normalised on the way out and the reply is normalised into
:class:`~assistant.llm.protocol.LLMResponse` / ``LLMStreamEvent`` on the way in,
so no vendor payload reaches the core (DEV_RULES rule 3). Transport failures
become the typed :class:`~assistant.errors.ProviderError` subclasses from EC-02.

``generate`` sends a non-streaming ``/api/chat`` request; ``stream`` sends the
same payload with ``"stream": true`` and reads the NDJSON chunks Ollama returns
(a delta per line, ``done`` plus counters on the last one). ``provider_config.
streaming = false`` makes ``stream`` fall back to the non-streaming request and
yield the whole reply as one event (B6).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from time import perf_counter
from typing import Any
from uuid import uuid4

import httpx
from pydantic import BaseModel, ValidationError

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
    LLMStreamEvent,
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


class OllamaConfig(BaseModel):
    """Provider-specific settings from ``llm.provider_config``.

    Keeping them here means a new provider never changes the shared
    :class:`~assistant.config.settings.LLMSettings` (``CLASS_DIAGRAM.md`` §6).
    """

    url: str = "http://localhost:11434"
    timeout_seconds: float = 300.0
    # MVP: no capability probing, capabilities are declared by configuration.
    tool_calling: bool = True
    streaming: bool = True
    context_window: int | None = None


class OllamaProvider(LLMProvider):
    """Local Ollama provider (``/api/chat``, streaming or single response)."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Build the adapter; ``transport`` exists for contract tests only."""
        self._settings = settings
        try:
            self._config = OllamaConfig.model_validate(
                dict(settings.llm.provider_config)
            )
        except ValidationError as exc:
            raise ConfigError(
                f"Invalid Ollama 'llm.provider_config': {exc}", code="invalid_config"
            ) from exc
        self._client = httpx.AsyncClient(
            base_url=self._config.url,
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
            streaming=self._config.streaming,
            context_window=self._config.context_window,
        )

    async def generate(self, request: LLMRequest) -> LLMResponse:
        """Send one non-streaming chat turn and normalise the reply."""
        model = self._settings.llm.model
        started = perf_counter()
        logger.info(
            "request provider=ollama model=%s messages=%d tools=%d",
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
        logger.debug("prompt tail provider=ollama: %s", preview(last_user))
        try:
            data = await self._post(_payload(model, request))
            response = _response(data)
        except Exception:
            logger.exception("request failed provider=ollama model=%s", model)
            raise
        elapsed = (perf_counter() - started) * 1000
        logger.info(
            "response provider=ollama model=%s finish=%s chars=%d tool_calls=%d "
            "duration_ms=%.0f",
            model,
            response.finish_reason,
            len(response.message.content),
            len(response.message.tool_calls),
            elapsed,
        )
        logger.debug("reply provider=ollama: %s", preview(response.message.content))
        return response

    async def stream(self, request: LLMRequest) -> AsyncIterator[LLMStreamEvent]:
        """Stream one chat turn as ``/api/chat`` NDJSON chunks (B6).

        Each chunk contributes a text delta; the final event carries the
        completed tool calls, the finish reason and the token counters. When
        ``provider_config.streaming`` is false the adapter falls back to the
        non-streaming request and yields the whole reply as one event, so a
        caller can always iterate a stream.
        """
        if not self.capabilities.streaming:
            reply = await self.generate(request)
            yield _final_event(
                reply.message.content,
                reply.message.tool_calls,
                reply.finish_reason,
                reply.usage,
            )
            return

        model = self._settings.llm.model
        started = perf_counter()
        logger.info(
            "request provider=ollama model=%s messages=%d tools=%d stream=true",
            model,
            len(request.messages),
            len(request.tools),
        )
        payload = _payload(model, request)
        payload["stream"] = True
        content: list[str] = []
        tool_calls: list[ToolCall] = []
        finish_reason = "stop"
        usage: Usage | None = None
        try:
            async with self._client.stream(
                "POST", "/api/chat", json=payload
            ) as response:
                await self._check_stream_status(response)
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    data = _json_object(line)
                    raw = data.get("message")
                    chunk = raw if isinstance(raw, dict) else {}
                    text = chunk.get("content")
                    if isinstance(text, str) and text:
                        content.append(text)
                        yield LLMStreamEvent(delta=text)
                    tool_calls.extend(_tool_calls(chunk.get("tool_calls")))
                    if data.get("done"):
                        finish_reason = _finish_reason(data.get("done_reason"))
                        usage = _usage(data)
        except httpx.TimeoutException as exc:
            raise ProviderTimeout(
                f"Ollama at {self._config.url} did not answer in time: {exc}"
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderUnavailable(
                f"Ollama is unreachable at {self._config.url}: {exc}"
            ) from exc
        except Exception:
            logger.exception("request failed provider=ollama model=%s", model)
            raise
        elapsed = (perf_counter() - started) * 1000
        logger.info(
            "response provider=ollama model=%s finish=%s chars=%d tool_calls=%d "
            "duration_ms=%.0f stream=true",
            model,
            finish_reason,
            sum(len(part) for part in content),
            len(tool_calls),
            elapsed,
        )
        logger.debug("reply provider=ollama: %s", preview("".join(content)))
        yield _final_event("", tool_calls, finish_reason, usage)

    async def aclose(self) -> None:
        """Release pooled connections (idempotent)."""
        await self._client.aclose()

    async def _check_stream_status(self, response: httpx.Response) -> None:
        """Turn an error status on a stream into the EC-02 ``ProviderError``."""
        if response.status_code < 400:
            return
        await response.aread()
        logger.warning("HTTP %d from Ollama", response.status_code)
        logger.debug("error body from Ollama: %s", preview(response.text))
        raise ProviderError(f"Ollama returned HTTP {response.status_code}.")

    async def _post(self, payload: dict[str, Any]) -> Any:
        """POST the payload, mapping every transport failure to EC-02 types."""
        try:
            response = await self._client.post("/api/chat", json=payload)
            response.raise_for_status()
            return response.json()
        except httpx.TimeoutException as exc:
            raise ProviderTimeout(
                f"Ollama at {self._config.url} did not answer in time: {exc}"
            ) from exc
        except httpx.HTTPStatusError as exc:
            logger.warning("HTTP %d from Ollama", exc.response.status_code)
            logger.debug("error body from Ollama: %s", preview(exc.response.text))
            raise ProviderError(
                f"Ollama returned HTTP {exc.response.status_code}."
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderUnavailable(
                f"Ollama is unreachable at {self._config.url}: {exc}"
            ) from exc
        except ValueError as exc:
            raise InvalidProviderResponse(
                "Ollama returned a body that is not JSON."
            ) from exc


def _payload(model: str, request: LLMRequest) -> dict[str, Any]:
    """Translate a neutral request into an Ollama ``/api/chat`` payload."""
    payload: dict[str, Any] = {
        "model": model,
        "messages": [_message_payload(message) for message in request.messages],
        "stream": False,
        "options": _options_payload(request.options),
    }
    tools = [_tool_payload(tool) for tool in request.tools]
    if tools:
        payload["tools"] = tools
    return payload


def _message_payload(message: Message) -> dict[str, Any]:
    """Translate one neutral message.

    Ollama has no tool-call ids, so ``tool_call_id`` is deliberately dropped:
    the correlation stays in the core history and never reaches the vendor.
    """
    payload: dict[str, Any] = {
        "role": message.role.value,
        "content": message.content,
    }
    if message.tool_calls:
        payload["tool_calls"] = [
            {"function": {"name": call.name, "arguments": call.arguments}}
            for call in message.tool_calls
        ]
    return payload


def _tool_payload(tool: ToolSpec) -> dict[str, Any]:
    """Translate one tool spec into Ollama's function schema."""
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
        payload["num_predict"] = options.max_tokens
    if options.stop:
        payload["stop"] = list(options.stop)
    return payload


def _json_object(line: str) -> dict[str, Any]:
    """Parse one NDJSON chunk, rejecting anything that is not a JSON object."""
    try:
        data = json.loads(line)
    except ValueError as exc:
        raise InvalidProviderResponse(
            "Ollama streamed a line that is not JSON."
        ) from exc
    if not isinstance(data, dict):
        raise InvalidProviderResponse("Ollama streamed JSON that is not an object.")
    return data


def _final_event(
    content: str,
    tool_calls: list[ToolCall],
    finish_reason: str,
    usage: Usage | None,
) -> LLMStreamEvent:
    """Build the closing event of a streamed reply (or a whole fallback reply)."""
    return LLMStreamEvent(
        delta=content,
        tool_calls=tool_calls,
        finish_reason=finish_reason,
        usage=usage,
        done=True,
    )


def _response(data: Any) -> LLMResponse:
    """Normalise an Ollama reply, rejecting shapes the contract cannot express."""
    if not isinstance(data, dict):
        raise InvalidProviderResponse("Ollama returned JSON that is not an object.")
    raw = data.get("message")
    if not isinstance(raw, dict):
        raise InvalidProviderResponse("Ollama response is missing a 'message' object.")
    content = raw.get("content")
    return LLMResponse(
        message=Message(
            role=Role.assistant,
            content=content if isinstance(content, str) else "",
            tool_calls=_tool_calls(raw.get("tool_calls")),
        ),
        finish_reason=_finish_reason(data.get("done_reason")),
        usage=_usage(data),
    )


def _tool_calls(raw: Any) -> list[ToolCall]:
    """Translate ``message.tool_calls`` into neutral :class:`ToolCall` values."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise InvalidProviderResponse(
            "Ollama returned 'tool_calls' that is not a list."
        )
    calls: list[ToolCall] = []
    for item in raw:
        function = item.get("function") if isinstance(item, dict) else None
        if not isinstance(function, dict) or not isinstance(function.get("name"), str):
            raise InvalidProviderResponse("Ollama returned a malformed tool call.")
        # Older Ollama builds send arguments as a JSON string.
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError as exc:
                raise InvalidProviderResponse(
                    "Ollama returned tool arguments that are not JSON."
                ) from exc
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise InvalidProviderResponse(
                "Ollama returned tool arguments that are not an object."
            )
        calls.append(
            ToolCall(
                # Ollama exposes no call id; the core still needs a stable one.
                id=f"call_{uuid4().hex}",
                name=function["name"],
                arguments=arguments,
            )
        )
    return calls


def _finish_reason(raw: Any) -> str:
    """Map ``done_reason`` (``stop``/``length``) to the neutral field."""
    return raw if isinstance(raw, str) and raw else "stop"


def _usage(data: dict[str, Any]) -> Usage | None:
    """Map Ollama's token counters; ``None`` when the server reports none."""
    prompt = data.get("prompt_eval_count")
    completion = data.get("eval_count")
    if not isinstance(prompt, int) and not isinstance(completion, int):
        return None
    total = (
        prompt + completion
        if isinstance(prompt, int) and isinstance(completion, int)
        else None
    )
    return Usage(
        prompt_tokens=prompt if isinstance(prompt, int) else None,
        completion_tokens=completion if isinstance(completion, int) else None,
        total_tokens=total,
    )
