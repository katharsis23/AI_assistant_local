"""Context building: English token estimation and budget enforcement."""

from __future__ import annotations

import math

import pytest

from assistant.config.settings import load_settings
from assistant.core.context import (
    ContextBuilder,
    DialogueMemorySource,
    FactsSource,
    HistorySource,
    PersonaSource,
    TokenEstimator,
)
from assistant.errors import InvalidRequest
from assistant.memory.service import MemoryService
from assistant.models import (
    Chat,
    ChatState,
    Message,
    Persona,
    Role,
    StoredMessage,
    ToolCall,
)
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
            stored
            for index in range(3)
            for stored in (
                StoredMessage(
                    id=f"u{index}",
                    chat_id="c1",
                    message=Message(role=Role.user, content="word " * 50),
                ),
                StoredMessage(
                    id=f"a{index}",
                    chat_id="c1",
                    message=Message(role=Role.assistant, content="word " * 50),
                ),
            )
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


# =========================================================================
# History selection (A3): newest completed turns first, atomic groups
# =========================================================================


def _turn(index: int, question: str, answer: str) -> list[StoredMessage]:
    return [
        StoredMessage(
            id=f"u{index}",
            chat_id="c1",
            message=Message(role=Role.user, content=question),
        ),
        StoredMessage(
            id=f"a{index}",
            chat_id="c1",
            message=Message(role=Role.assistant, content=answer),
        ),
    ]


def _tool_turn() -> list[StoredMessage]:
    calls = [
        ToolCall(id="t1", name="alpha"),
        ToolCall(id="t2", name="beta"),
        ToolCall(id="t3", name="gamma"),
    ]
    return [
        StoredMessage(
            id="u1",
            chat_id="c1",
            message=Message(role=Role.user, content="run three tools"),
        ),
        StoredMessage(
            id="a1",
            chat_id="c1",
            message=Message(role=Role.assistant, tool_calls=calls),
        ),
        StoredMessage(
            id="r1",
            chat_id="c1",
            message=Message(role=Role.tool, content="one", tool_call_id="t1"),
        ),
        StoredMessage(
            id="r2",
            chat_id="c1",
            message=Message(role=Role.tool, content="two", tool_call_id="t2"),
        ),
        StoredMessage(
            id="r3",
            chat_id="c1",
            message=Message(role=Role.tool, content="three", tool_call_id="t3"),
        ),
        StoredMessage(
            id="a2",
            chat_id="c1",
            message=Message(role=Role.assistant, content="all done"),
        ),
    ]


def _history_state(history: list[StoredMessage]) -> ChatState:
    return ChatState(
        chat=Chat(id="c1", persona_id="p1"),
        persona=Persona(id="p1", name="Test", system_prompt="You are helpful."),
        history=history,
    )


def _history_builder(*, budget: int, reserved: int = 0) -> ContextBuilder:
    return ContextBuilder(
        sources=[PersonaSource(), HistorySource()],
        estimator=TokenEstimator(),
        budget_tokens=budget,
        reserved_output_tokens=reserved,
    )


async def test_budget_keeps_the_newest_turn_and_restores_chronological_order() -> None:
    history = _turn(1, "first question", "first answer") + _turn(
        2, "second question", "second answer"
    )
    builder = _history_builder(budget=15)

    request = await builder.build(_history_state(history), "now", tools=[])

    assert [message.content for message in request.messages] == [
        "You are helpful.",
        "second question",
        "second answer",
        "now",
    ]


async def test_an_oversized_newest_turn_drops_the_older_history_too() -> None:
    history = _turn(1, "hi", "yo") + _turn(2, "x" * 400, "y" * 400)
    builder = _history_builder(budget=60)

    request = await builder.build(_history_state(history), "now", tools=[])

    assert [message.content for message in request.messages] == [
        "You are helpful.",
        "now",
    ]


async def test_a_turn_with_multiple_tool_calls_is_kept_whole() -> None:
    builder = _history_builder(budget=20)

    request = await builder.build(_history_state(_tool_turn()), "now", tools=[])

    assert [message.role for message in request.messages] == [
        Role.system,
        Role.user,
        Role.assistant,
        Role.tool,
        Role.tool,
        Role.tool,
        Role.assistant,
        Role.user,
    ]
    assert [message.tool_call_id for message in request.messages[3:6]] == [
        "t1",
        "t2",
        "t3",
    ]


async def test_a_turn_with_multiple_tool_calls_is_dropped_whole() -> None:
    builder = _history_builder(budget=12)

    request = await builder.build(_history_state(_tool_turn()), "now", tools=[])

    assert [message.role for message in request.messages] == [Role.system, Role.user]


async def test_an_unanswered_tool_call_is_not_injected() -> None:
    history = [
        StoredMessage(
            id="u1",
            chat_id="c1",
            message=Message(role=Role.user, content="q"),
        ),
        StoredMessage(
            id="a1",
            chat_id="c1",
            message=Message(
                role=Role.assistant, tool_calls=[ToolCall(id="t1", name="alpha")]
            ),
        ),
    ]

    request = await _history_builder(budget=200).build(
        _history_state(history), "now", tools=[]
    )

    assert [message.role for message in request.messages] == [Role.system, Role.user]


async def test_a_turn_without_a_final_answer_is_not_injected() -> None:
    history = [
        StoredMessage(
            id="u1",
            chat_id="c1",
            message=Message(role=Role.user, content="q"),
        ),
        StoredMessage(
            id="a1",
            chat_id="c1",
            message=Message(
                role=Role.assistant, tool_calls=[ToolCall(id="t1", name="alpha")]
            ),
        ),
        StoredMessage(
            id="r1",
            chat_id="c1",
            message=Message(role=Role.tool, content="result", tool_call_id="t1"),
        ),
    ]

    request = await _history_builder(budget=200).build(
        _history_state(history), "now", tools=[]
    )

    assert [message.role for message in request.messages] == [Role.system, Role.user]


async def test_an_orphan_tool_result_is_not_injected() -> None:
    history = [
        StoredMessage(
            id="u1",
            chat_id="c1",
            message=Message(role=Role.user, content="q"),
        ),
        StoredMessage(
            id="r1",
            chat_id="c1",
            message=Message(role=Role.tool, content="ghost", tool_call_id="missing"),
        ),
        StoredMessage(
            id="a1",
            chat_id="c1",
            message=Message(role=Role.assistant, content="done"),
        ),
    ]

    request = await _history_builder(budget=200).build(
        _history_state(history), "now", tools=[]
    )

    assert [message.role for message in request.messages] == [Role.system, Role.user]


async def test_messages_before_the_first_user_message_are_ignored() -> None:
    history = [
        StoredMessage(
            id="x1",
            chat_id="c1",
            message=Message(role=Role.assistant, content="older answer"),
        ),
        StoredMessage(
            id="x2",
            chat_id="c1",
            message=Message(role=Role.tool, content="older result", tool_call_id="tx"),
        ),
        *_turn(1, "next question", "next answer"),
    ]

    request = await _history_builder(budget=200).build(
        _history_state(history), "now", tools=[]
    )

    assert [message.content for message in request.messages] == [
        "You are helpful.",
        "next question",
        "next answer",
        "now",
    ]


async def test_empty_history_leaves_the_persona_and_the_query() -> None:
    request = await _history_builder(budget=100).build(
        _history_state([]), "now", tools=[]
    )

    assert [message.role for message in request.messages] == [Role.system, Role.user]
    assert request.messages[-1].content == "now"


async def test_required_context_over_the_budget_raises_an_explicit_error() -> None:
    builder = _history_builder(budget=5, reserved=2)

    with pytest.raises(InvalidRequest) as error:
        await builder.build(_history_state([]), "Hello", tools=[])

    assert error.value.code == "context_budget_exceeded"
