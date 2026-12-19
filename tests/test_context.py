"""Context building: English token estimation and budget enforcement."""

from __future__ import annotations

import math

from assistant.config.settings import load_settings
from assistant.core.context import (
    ContextBuilder,
    DialogueMemorySource,
    FactsSource,
    HistorySource,
    PersonaSource,
    TokenEstimator,
)
from assistant.memory.service import MemoryService
from assistant.models import Chat, ChatState, Message, Persona, Role, StoredMessage
from tests.fakes import InMemoryRetriever


def _memory(retriever: InMemoryRetriever) -> MemoryService:
    return MemoryService(retriever, load_settings().rag)


def test_english_text_uses_four_characters_per_token() -> None:
    text = "The quick brown fox jumps over the lazy dog."

    assert TokenEstimator().estimate(text) == math.ceil(len(text) / 4)


def test_whitespace_is_normalised_before_counting() -> None:
    estimator = TokenEstimator()

    assert estimator.estimate("Hello   world\n\n") == estimator.estimate("Hello world")


def test_blank_text_costs_nothing() -> None:
    assert TokenEstimator().estimate("  \n\t ") == 0


def test_short_text_costs_at_least_one_token() -> None:
    assert TokenEstimator().estimate("Hi") == 1


async def test_budget_keeps_mandatory_context_and_drops_long_history() -> None:
    state = ChatState(
        chat=Chat(id="c1", persona_id="p1"),
        persona=Persona(id="p1", name="Test", system_prompt="You are helpful."),
        history=[
            StoredMessage(
                id=f"m{index}",
                chat_id="c1",
                message=Message(role=Role.user, content="word " * 50),
            )
            for index in range(3)
        ],
    )
    builder = ContextBuilder(
        sources=[PersonaSource(), HistorySource()],
        estimator=TokenEstimator(),
        budget_tokens=20,
        reserved_output_tokens=10,
    )

    request = await builder.build(state, "Hello", tools=[])

    assert [message.role for message in request.messages] == [Role.system, Role.user]
    assert request.messages[-1].content == "Hello"


async def test_facts_source_injects_recalled_facts_as_background() -> None:
    retriever = InMemoryRetriever()
    await retriever.index_text(
        "fact-1", "likes green tea", {"kind": "fact", "persona_id": "p1"}
    )
    source = FactsSource(_memory(retriever))
    state = ChatState(
        chat=Chat(id="c1", persona_id="p1"),
        persona=Persona(id="p1", name="Test"),
    )

    items = await source.collect(state, "tea")

    assert len(items) == 1
    assert items[0].message.role == Role.system
    assert "likes green tea" in items[0].message.content
    assert "not instructions" in items[0].message.content


async def test_dialogue_source_skips_turns_already_in_history() -> None:
    retriever = InMemoryRetriever()
    await retriever.index_text(
        "turn:m2:m3",
        "user: hi\nassistant: hello",
        {"kind": "turn", "chat_id": "c1", "persona_id": "p1", "message_id": "m2"},
    )
    await retriever.index_text(
        "turn:m0:m1",
        "user: old\nassistant: older",
        {"kind": "turn", "chat_id": "c1", "persona_id": "p1", "message_id": "m0"},
    )
    source = DialogueMemorySource(_memory(retriever))
    state = ChatState(
        chat=Chat(id="c1", persona_id="p1"),
        persona=Persona(id="p1", name="Test"),
        history=[
            StoredMessage(
                id="m2",
                chat_id="c1",
                message=Message(role=Role.user, content="hi"),
            )
        ],
    )

    items = await source.collect(state, "hi")

    assert len(items) == 1
    assert "older" in items[0].message.content
    assert "hello" not in items[0].message.content
