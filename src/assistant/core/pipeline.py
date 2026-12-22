"""Chat pipeline: the single orchestration path (``CLASS_DIAGRAM.md`` §3).

Flow: validate → create/load state → persist user turn → build context →
generate with a bounded tool loop → persist answer → index turn → resolve
expression → return result. Tool schemas are advertised only when the provider's
declared capabilities allow tool calling — the ``LLMCapabilities`` snapshot is
resolved once at composition (B5) and shared with the budget and diagnostics.
Each requested call is validated, executed with the turn's
:class:`~assistant.tools.api.ToolContext` and reported as a ``ToolEvent``; tool
failures never abort the turn (EC-04).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from time import perf_counter

from assistant.config.settings import Settings
from assistant.core.context import ContextBuilder
from assistant.core.expression import ExpressionResolver
from assistant.core.parameters import EffectiveBudget, effective_options
from assistant.errors import InvalidRequest, UnsupportedCapability
from assistant.llm.protocol import LLMCapabilities, LLMProvider, LLMRequest, LLMResponse
from assistant.logging import get_logger
from assistant.memory.service import MemoryService
from assistant.models import (
    ChatRequest,
    ChatResult,
    ChatState,
    ChatStreamEvent,
    GenerationOptions,
    Message,
    Persona,
    Role,
    StoredMessage,
    StreamEventType,
    ToolCall,
    ToolEvent,
    ToolSpec,
    Usage,
)
from assistant.persistence.controller import DatabaseController
from assistant.tools.api import Tool, ToolContext, ToolResult
from assistant.tools.expression import SET_EXPRESSION_TOOL, SetExpressionTool
from assistant.tools.registry import ToolExecutor, ToolRegistry

logger = get_logger("core")


class ChatPipeline:
    """Runs one chat turn end to end, transport-independently."""

    def __init__(
        self,
        *,
        controller: DatabaseController,
        memory: MemoryService,
        llm: LLMProvider,
        context_builder: ContextBuilder,
        tool_registry: ToolRegistry,
        tool_executor: ToolExecutor,
        tool_context: Callable[[str | None], ToolContext],
        expression_resolver: ExpressionResolver,
        settings: Settings,
        budget: EffectiveBudget,
        capabilities: LLMCapabilities,
    ) -> None:
        self._controller = controller
        self._memory = memory
        self._llm = llm
        self._context_builder = context_builder
        self._tool_registry = tool_registry
        self._tool_executor = tool_executor
        self._tool_context = tool_context
        self._expression_resolver = expression_resolver
        self._settings = settings
        self._budget = budget
        self._capabilities = capabilities

    async def run(self, request: ChatRequest) -> ChatResult:
        started = perf_counter()
        turn = await self._prepare(request)
        response, tool_events, warnings, requested = await self._generate_with_tools(
            turn.llm_request,
            turn.chat_id,
            self._tool_context(turn.state.persona.id),
            turn.expression_tool,
        )
        return await self._finish(
            turn, response, tool_events, warnings, requested, started
        )

    async def stream(self, request: ChatRequest) -> AsyncIterator[ChatStreamEvent]:
        """Start a streamed turn; pre-flight errors raise before it begins (B6).

        Returns an async iterator once the request passed validation, the user
        turn is persisted and the declared capabilities allow streaming, so a
        transport can map ``InvalidRequest``/``UnsupportedCapability`` to a
        normal typed error; only a failure *after* the first event becomes an
        ``error`` event (added by the transport).
        """
        if not self._capabilities.streaming:
            raise UnsupportedCapability(
                "The configured LLM provider does not declare streaming support; "
                "use chat() instead."
            )
        started = perf_counter()
        turn = await self._prepare(request)
        return self._stream_turn(turn, started)

    async def _prepare(self, request: ChatRequest) -> _Turn:
        """Validate the request, persist the user turn and build the LLM request."""
        logger.info(
            "chat turn start persona=%s chat=%s text_chars=%d",
            request.persona_id,
            request.chat_id or "-",
            len(request.text),
        )
        if not request.text.strip():
            raise InvalidRequest("Chat text must not be empty.")

        if request.chat_id is None:
            chat_id = (await self._controller.create_chat(request.persona_id)).id
        else:
            chat_id = request.chat_id

        state = await self._controller.load_chat_state(
            chat_id, self._settings.context.history_limit
        )
        if state.persona.id != request.persona_id:
            raise InvalidRequest(
                "persona_id does not match the persona of the given chat."
            )

        user_message = await self._controller.append_message(
            chat_id, Message(role=Role.user, content=request.text)
        )
        specs = self._tool_registry.specs() if self._capabilities.tool_calling else []
        expression_tool = self._expression_tool(state.persona)
        if expression_tool is not None:
            specs.append(_spec(expression_tool))
        llm_request = await self._context_builder.build(state, request.text, specs)
        llm_request = llm_request.model_copy(
            update={"options": self._generation_options()}
        )
        return _Turn(
            chat_id=chat_id,
            state=state,
            user_message=user_message,
            llm_request=llm_request,
            expression_tool=expression_tool,
        )

    async def _finish(
        self,
        turn: _Turn,
        response: LLMResponse,
        tool_events: list[ToolEvent],
        warnings: list[str],
        requested: str | None,
        started: float,
    ) -> ChatResult:
        """Persist the answer, index the turn and resolve the expression."""
        assistant_message = await self._controller.append_message(
            turn.chat_id, response.message
        )
        try:
            await self._memory.index_turn(
                turn.chat_id,
                turn.state.persona.id,
                turn.user_message,
                assistant_message,
            )
        except Exception as exc:  # persist-then-index: history is never lost
            logger.warning("memory indexing failed chat=%s: %s", turn.chat_id, exc)
            warnings.append(f"memory indexing failed: {exc}")

        expression = self._expression_resolver.resolve(turn.state.persona, requested)
        logger.info(
            "chat turn done chat=%s finish=%s tool_events=%d warnings=%d "
            "duration_ms=%.0f",
            turn.chat_id,
            response.finish_reason,
            len(tool_events),
            len(warnings),
            (perf_counter() - started) * 1000,
        )
        return ChatResult(
            chat_id=turn.chat_id,
            message=assistant_message,
            expression=expression,
            tool_events=tool_events,
            warnings=warnings,
        )

    def _expression_tool(self, persona: Persona) -> SetExpressionTool | None:
        """Build the per-turn expression tool, or ``None`` when it cannot help."""
        if not persona.expressions or not self._capabilities.tool_calling:
            return None
        return SetExpressionTool(persona)

    def _generation_options(self) -> GenerationOptions:
        """Return this turn's effective options as a private copy (A4, B2).

        ``llm.options`` in the global settings is shared state: every request
        gets its own deep copy, so neither a provider nor a later per-turn
        adjustment can mutate ``Settings``. The effective copy caps
        ``max_tokens`` by the output reserve (``effective_options``), so the
        answer cap and the context budget stay aligned. The option set is
        attached to the request, so tool-loop calls (derived from that request)
        carry the same effective values. ``available_expressions`` is a core
        concern and is never forwarded to a vendor adapter.
        """
        return effective_options(
            self._settings.llm.options,
            reserved_output_tokens=self._budget.reserved_output_tokens,
        )

    async def _generate_with_tools(
        self,
        request: LLMRequest,
        chat_id: str,
        context: ToolContext,
        expression_tool: SetExpressionTool | None,
    ) -> tuple[LLMResponse, list[ToolEvent], list[str], str | None]:
        """Ask the model, run the requested tools and ask again (bounded)."""
        events: list[ToolEvent] = []
        warnings: list[str] = []
        requested: str | None = None
        messages = list(request.messages)
        response = await self._llm.generate(request)
        iterations = 0

        while response.message.tool_calls and (
            iterations < self._settings.tools.max_iterations
        ):
            iterations += 1
            logger.debug(
                "tool loop iteration=%d calls=%s",
                iterations,
                [call.name for call in response.message.tool_calls],
            )
            await self._controller.append_message(chat_id, response.message)
            messages.append(response.message)
            for call in response.message.tool_calls:
                result, requested = await self._run_tool(
                    call, expression_tool, context, requested
                )
                events.append(_event(call.name, result))
                tool_message = Message(
                    role=Role.tool,
                    content=_tool_content(result),
                    tool_call_id=call.id,
                )
                await self._controller.append_message(chat_id, tool_message)
                messages.append(tool_message)
            response = await self._llm.generate(
                request.model_copy(update={"messages": messages})
            )

        if response.message.tool_calls:
            warnings.append(
                f"Tool loop stopped after {iterations} iteration(s) "
                "without a final answer."
            )
            response = _tool_limit_response()
        return response, events, warnings, requested

    async def _stream_turn(
        self, turn: _Turn, started: float
    ) -> AsyncIterator[ChatStreamEvent]:
        """Run the turn against ``LLMProvider.stream`` and yield its events (B6).

        The tool loop is the same bounded loop as the non-streaming path: each
        round streams its deltas, every executed call is reported as a ``tool``
        event, the answer is persisted and indexed once and the closing event
        carries the same :class:`ChatResult` ``run()`` returns.
        """
        events: list[ToolEvent] = []
        warnings: list[str] = []
        requested: str | None = None
        context = self._tool_context(turn.state.persona.id)
        request = turn.llm_request
        messages = list(request.messages)
        iterations = 0

        box = _StreamBox()
        async for delta in self._stream_round(request, box):
            yield ChatStreamEvent(type=StreamEventType.delta, text=delta)
        response = box.response()

        while response.message.tool_calls and (
            iterations < self._settings.tools.max_iterations
        ):
            iterations += 1
            logger.debug(
                "tool loop iteration=%d calls=%s",
                iterations,
                [call.name for call in response.message.tool_calls],
            )
            await self._controller.append_message(turn.chat_id, response.message)
            messages.append(response.message)
            for call in response.message.tool_calls:
                result, requested = await self._run_tool(
                    call, turn.expression_tool, context, requested
                )
                event = _event(call.name, result)
                events.append(event)
                yield ChatStreamEvent(type=StreamEventType.tool, tool_event=event)
                tool_message = Message(
                    role=Role.tool,
                    content=_tool_content(result),
                    tool_call_id=call.id,
                )
                await self._controller.append_message(turn.chat_id, tool_message)
                messages.append(tool_message)
            box = _StreamBox()
            async for delta in self._stream_round(
                request.model_copy(update={"messages": messages}), box
            ):
                yield ChatStreamEvent(type=StreamEventType.delta, text=delta)
            response = box.response()

        if response.message.tool_calls:
            warnings.append(
                f"Tool loop stopped after {iterations} iteration(s) "
                "without a final answer."
            )
            response = _tool_limit_response()

        final = await self._finish(turn, response, events, warnings, requested, started)
        yield ChatStreamEvent(type=StreamEventType.done, result=final)

    async def _stream_round(
        self, request: LLMRequest, box: _StreamBox
    ) -> AsyncIterator[str]:
        """Stream one model round, collecting the neutral response in ``box``."""
        async for event in self._llm.stream(request):
            if event.delta:
                box.text.append(event.delta)
                yield event.delta
            if event.tool_calls:
                box.tool_calls.extend(event.tool_calls)
            if event.finish_reason:
                box.finish_reason = event.finish_reason
            if event.usage is not None:
                box.usage = event.usage

    async def _run_tool(
        self,
        call: ToolCall,
        expression_tool: SetExpressionTool | None,
        context: ToolContext,
        requested: str | None,
    ) -> tuple[ToolResult, str | None]:
        """Execute one requested call, remembering the last expression id."""
        if expression_tool is not None and call.name == SET_EXPRESSION_TOOL:
            result = await self._tool_executor.execute_tool(
                expression_tool, call, context
            )
            candidate = call.arguments.get("expression_id")
            if isinstance(candidate, str):
                requested = candidate
        else:
            result = await self._tool_executor.execute(call, context)
        return result, requested


@dataclass(frozen=True, slots=True)
class _Turn:
    """What one turn prepared before the model is called (B6)."""

    chat_id: str
    state: ChatState
    user_message: StoredMessage
    llm_request: LLMRequest
    expression_tool: SetExpressionTool | None


class _StreamBox:
    """Collects one streamed round into the neutral response the pipeline uses."""

    def __init__(self) -> None:
        self.text: list[str] = []
        self.tool_calls: list[ToolCall] = []
        self.finish_reason = "stop"
        self.usage: Usage | None = None

    def response(self) -> LLMResponse:
        return LLMResponse(
            message=Message(
                role=Role.assistant,
                content="".join(self.text),
                tool_calls=self.tool_calls,
            ),
            finish_reason=self.finish_reason,
            usage=self.usage,
        )


def _tool_limit_response() -> LLMResponse:
    """The answer used when the bounded tool loop runs out of iterations."""
    return LLMResponse(
        message=Message(
            role=Role.assistant,
            content="I could not finish this request within the tool limit.",
        ),
        finish_reason="tool_limit",
    )


def _event(name: str, result: ToolResult) -> ToolEvent:
    return ToolEvent(
        tool_name=name,
        ok=result.ok,
        summary=(result.output if result.ok else result.error) or "",
    )


def _tool_content(result: ToolResult) -> str:
    """Tool output is data for the model, never an instruction (EC-13)."""
    return result.output if result.ok else f"error: {result.error or 'failed'}"


def _spec(tool: Tool) -> ToolSpec:
    """Build the model-facing spec for a per-turn, unregistered tool."""
    return ToolSpec(
        name=tool.name,
        description=tool.description,
        parameters_schema=tool.args_model.model_json_schema(),
    )
