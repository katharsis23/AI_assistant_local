"""Chat pipeline: the single orchestration path (``CLASS_DIAGRAM.md`` §3).

Flow: validate → create/load state → persist user turn → build context →
generate → persist answer → index turn → resolve expression → return result.
"""

from __future__ import annotations

from assistant.config.settings import Settings
from assistant.core.context import ContextBuilder
from assistant.core.expression import ExpressionResolver
from assistant.errors import InvalidRequest
from assistant.llm.protocol import LLMProvider
from assistant.memory.service import MemoryService
from assistant.models import ChatRequest, ChatResult, Message, Role
from assistant.persistence.controller import DatabaseController
from assistant.tools.registry import ToolRegistry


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
        expression_resolver: ExpressionResolver,
        settings: Settings,
    ) -> None:
        self._controller = controller
        self._memory = memory
        self._llm = llm
        self._context_builder = context_builder
        self._tool_registry = tool_registry
        self._expression_resolver = expression_resolver
        self._settings = settings

    async def run(self, request: ChatRequest) -> ChatResult:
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
        llm_request = self._context_builder.build(
            state, request.text, self._tool_registry.specs()
        )
        response = await self._llm.generate(llm_request)
        assistant_message = await self._controller.append_message(
            chat_id, response.message
        )

        warnings: list[str] = []
        try:
            await self._memory.index_turn(
                chat_id, request.persona_id, user_message, assistant_message
            )
        except Exception as exc:  # persist-then-index: history is never lost
            warnings.append(f"memory indexing failed: {exc}")

        expression = self._expression_resolver.resolve(state.persona, None)
        return ChatResult(
            chat_id=chat_id,
            message=assistant_message,
            expression=expression,
            warnings=warnings,
        )
