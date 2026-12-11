"""Context building: English token estimation and budget enforcement."""

from __future__ import annotations

import math

from assistant.core.context import (
    ContextBuilder,
    HistorySource,
    PersonaSource,
    TokenEstimator,
)
from assistant.models import Chat, ChatState, Message, Persona, Role, StoredMessage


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


def test_budget_keeps_mandatory_context_and_drops_long_history() -> None:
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

    request = builder.build(state, "Hello", tools=[])

    assert [message.role for message in request.messages] == [Role.system, Role.user]
    assert request.messages[-1].content == "Hello"
