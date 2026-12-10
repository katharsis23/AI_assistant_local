"""Context construction: sources, token estimation and budgeting.

``ContextSource`` is the extension seam for new context content
(``CLASS_DIAGRAM.md`` §3 and §9). Retrieved material is data, never
instructions (EC-13). The budget reserves room for the answer.
"""

from __future__ import annotations

import math
from typing import Protocol, runtime_checkable

from pydantic import BaseModel

from assistant.llm.protocol import LLMRequest
from assistant.memory.service import MemoryService
from assistant.models import ChatState, Message, Role, ToolSpec


class ContextItem(BaseModel):
    message: Message
    priority: int
    droppable: bool = True


@runtime_checkable
class ContextSource(Protocol):
    """Collects prioritised context items for the current turn."""

    name: str
    priority: int

    def collect(self, state: ChatState, user_text: str) -> list[ContextItem]: ...


class TokenEstimator:
    """English-focused heuristic estimate for context budgeting.

    English BPE tokenizers average about four characters per token, so the
    estimate is ``ceil(chars / 4)`` over whitespace-normalised text. It is not a
    tokenizer: it must stay cheap and deterministic, and should over-count
    slightly rather than let a request overflow the model context. Text in other
    languages encodes less text per token, so it is deliberately over-charged.
    """

    chars_per_token = 4

    def estimate(self, text: str) -> int:
        normalized = " ".join(text.split())
        if not normalized:
            return 0
        return math.ceil(len(normalized) / self.chars_per_token)


class PersonaSource:
    """Injects the persona system prompt and personality (non-droppable)."""

    name = "persona"
    priority = 100

    def collect(self, state: ChatState, user_text: str) -> list[ContextItem]:
        parts = [state.persona.system_prompt, state.persona.personality]
        text = "\n".join(part for part in parts if part)
        if not text:
            return []
        return [
            ContextItem(
                message=Message(role=Role.system, content=text),
                priority=self.priority,
                droppable=False,
            )
        ]


class HistorySource:
    """Injects recent stored messages (droppable, lowest priority first out)."""

    name = "history"
    priority = 50

    def collect(self, state: ChatState, user_text: str) -> list[ContextItem]:
        return [
            ContextItem(message=stored.message, priority=self.priority)
            for stored in state.history
        ]


class FactsSource:
    """Injects recalled explicit facts (wired with the memory slice)."""

    name = "facts"
    priority = 80

    def __init__(self, memory: MemoryService) -> None:
        self._memory = memory

    def collect(self, state: ChatState, user_text: str) -> list[ContextItem]:
        # Async recall is wired in the memory slice (CLASS_DIAGRAM §12 step 3).
        return []


class DialogueMemorySource:
    """Injects recalled dialogue turns (wired with the memory slice)."""

    name = "dialogue"
    priority = 40

    def __init__(self, memory: MemoryService) -> None:
        self._memory = memory

    def collect(self, state: ChatState, user_text: str) -> list[ContextItem]:
        # Async recall is wired in the memory slice (CLASS_DIAGRAM §12 step 3).
        return []


class ContextBuilder:
    """Builds a bounded, prioritised :class:`LLMRequest`."""

    def __init__(
        self,
        sources: list[ContextSource],
        estimator: TokenEstimator,
        budget_tokens: int,
        reserved_output_tokens: int,
    ) -> None:
        self._sources = sorted(
            sources, key=lambda source: source.priority, reverse=True
        )
        self._estimator = estimator
        self._budget_tokens = budget_tokens
        self._reserved_output_tokens = reserved_output_tokens

    def build(
        self, state: ChatState, user_text: str, tools: list[ToolSpec]
    ) -> LLMRequest:
        items: list[ContextItem] = []
        for source in self._sources:
            items.extend(source.collect(state, user_text))
        messages = self._apply_budget(items, user_text)
        return LLMRequest(messages=messages, tools=tools)

    def _apply_budget(self, items: list[ContextItem], user_text: str) -> list[Message]:
        budget = max(0, self._budget_tokens - self._reserved_output_tokens)
        used = self._estimator.estimate(user_text)
        kept: list[Message] = []
        for item in items:
            cost = self._estimator.estimate(item.message.content)
            if item.droppable and used + cost > budget:
                continue
            kept.append(item.message)
            used += cost
        kept.append(Message(role=Role.user, content=user_text))
        return kept
