"""Assistant facade: the single public surface (``CLASS_DIAGRAM.md`` §2).

Every method is ``async``; inputs and outputs are JSON-serializable Pydantic
models. Errors are typed exceptions with stable codes.
"""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AsyncExitStack

from assistant.config.settings import Settings
from assistant.core.context import (
    BasePromptSource,
    ContextBuilder,
    DialogueMemorySource,
    FactsSource,
    HistorySource,
    PersonaSource,
    TokenEstimator,
)
from assistant.core.expression import ExpressionResolver
from assistant.core.personas import default_persona
from assistant.core.pipeline import ChatPipeline
from assistant.llm.protocol import LLMProvider
from assistant.logging import get_logger
from assistant.memory.protocol import Retriever
from assistant.memory.service import MemoryService
from assistant.models import (
    Chat,
    ChatRequest,
    ChatResult,
    HealthReport,
    MemoryEntry,
    Persona,
    StoredMessage,
)
from assistant.persistence.controller import DatabaseController
from assistant.persistence.protocol import DatabaseProvider
from assistant.tools.api import Tool, ToolContext
from assistant.tools.registry import ToolExecutor, ToolRegistry

logger = get_logger("core")


class Assistant:
    """Transport-independent facade over the assistant application."""

    def __init__(
        self,
        *,
        settings: Settings,
        llm: LLMProvider,
        database: DatabaseProvider,
        retriever: Retriever,
        tools: Sequence[Tool] = (),
    ) -> None:
        self._settings = settings
        self._llm = llm
        self._database = database  # We should use Controller instead of Provider directly. And bootstrap controller
        self._retriever = retriever
        # The facade is the single owner of the three providers: the stack
        # closes them in LIFO order (llm, retriever, database) exactly once.
        self._exit_stack = AsyncExitStack()
        self._exit_stack.push_async_callback(self._database.aclose)
        self._exit_stack.push_async_callback(self._retriever.aclose)
        self._exit_stack.push_async_callback(self._llm.aclose)
        self._controller = DatabaseController(database)
        self._memory = MemoryService(retriever, settings.rag)
        self._tool_registry = ToolRegistry()
        self._tool_registry.register_all(tools)
        self._tool_executor = ToolExecutor(self._tool_registry)
        self._expression = ExpressionResolver()
        self._context = ContextBuilder(
            sources=[
                BasePromptSource(),
                PersonaSource(),
                FactsSource(self._memory),
                HistorySource(),
                DialogueMemorySource(self._memory),
            ],
            estimator=TokenEstimator(),
            budget_tokens=settings.context.context_budget_tokens,
            reserved_output_tokens=settings.context.reserved_output_tokens,
        )
        self._pipeline = ChatPipeline(
            controller=self._controller,
            memory=self._memory,
            llm=llm,
            context_builder=self._context,
            tool_registry=self._tool_registry,
            tool_executor=self._tool_executor,
            tool_context=self._tool_context,
            expression_resolver=self._expression,
            settings=settings,
        )

    async def start(self) -> None:
        """Prepare the application: apply migrations and seed the default persona.

        Called by :func:`assistant.bootstrap.build_assistant` at startup, so a
        store that cannot be opened (or was written by a newer build, EC-07)
        fails startup instead of surfacing later as a ``health()`` detail. Both
        steps are idempotent, so calling ``start()`` again is harmless.

        The startup audit reports reserved persona ids found in stored data
        (A5): those rows are left in place and only logged, never deleted.
        """
        await self._controller.init_schema()
        await self._controller.ensure_persona(default_persona())
        for finding in await self._controller.audit_reserved_scopes():
            logger.warning("scope audit: %s", finding)

    async def chat(self, request: ChatRequest) -> ChatResult:
        return await self._pipeline.run(request)

    async def create_chat(self, persona_id: str) -> Chat:
        return await self._controller.create_chat(persona_id)

    async def list_chats(self) -> list[Chat]:
        return await self._controller.list_chats()

    async def get_history(self, chat_id: str, limit: int = 50) -> list[StoredMessage]:
        return await self._controller.get_history(chat_id, limit)

    async def delete_chat(self, chat_id: str) -> None:
        await self._controller.delete_chat(chat_id)
        await self._memory.purge_chat(chat_id)

    async def list_personas(self) -> list[Persona]:
        return await self._controller.list_personas()

    async def get_persona(self, persona_id: str) -> Persona:
        return await self._controller.get_persona(persona_id)

    async def save_persona(self, persona: Persona) -> Persona:
        return await self._controller.save_persona(persona)

    async def delete_persona(self, persona_id: str) -> None:
        await self._controller.delete_persona(persona_id)

    async def list_memories(self, persona_id: str | None = None) -> list[MemoryEntry]:
        return await self._controller.list_memory_entries(persona_id)

    async def remember(self, text: str, persona_id: str | None = None) -> MemoryEntry:
        return await self._remember_fact(text, persona_id)

    def _tool_context(self, persona_id: str | None) -> ToolContext:
        """Build the capabilities handed to every tool call of one chat turn."""
        return ToolContext(
            settings=self._settings,
            remember=self._remember_fact,
            persona_id=persona_id,
        )

    async def _remember_fact(self, text: str, persona_id: str | None) -> MemoryEntry:
        """Remember-a-fact use case shared by the facade and the tool API."""
        entry = await self._memory.remember_fact(text, persona_id)
        return await self._controller.save_memory_entry(entry)

    async def delete_memory(self, memory_id: str) -> None:
        await self._controller.delete_memory_entry(memory_id)
        await self._memory.delete_memory(memory_id)

    async def health(self) -> HealthReport:
        details: dict[str, str] = {}

        try:
            _ = self._llm.capabilities
            llm_ok = True
        except Exception as exc:  # provider failure is data (EC-02)
            llm_ok = False
            details["llm"] = f"{type(exc).__name__}: {exc}"

        try:
            await self._database.get_messages("__healthcheck__", limit=1)
            database_ok = True
        except Exception as exc:
            database_ok = False
            details["database"] = f"{type(exc).__name__}: {exc}"

        try:
            await self._retriever.retrieve("__healthcheck__", top_k=0)
            retriever_ok = True
        except Exception as exc:
            retriever_ok = False
            details["retriever"] = f"{type(exc).__name__}: {exc}"

        return HealthReport(
            llm_ok=llm_ok,
            database_ok=database_ok,
            retriever_ok=retriever_ok,
            details=details,
        )

    async def close(self) -> None:
        """Close every owned provider once.

        ``AsyncExitStack`` runs the registered closers (llm, retriever,
        database) even when one of them fails, then drains them: a failing
        closer never blocks the rest, a repeat call is a no-op, and a close
        interrupted by cancellation still runs the remaining closers (the
        interrupted one is not retried).
        """
        await self._exit_stack.aclose()
