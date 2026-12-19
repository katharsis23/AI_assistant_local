"""B4: core few-shot style examples, ordered, droppable and switchable."""

from __future__ import annotations

from assistant.config.settings import load_settings
from assistant.core.assistant import Assistant
from assistant.core.context import (
    BasePromptSource,
    ContextBuilder,
    FactsSource,
    FewShotSource,
    HistorySource,
    PersonaSource,
    TokenEstimator,
)
from assistant.core.personas import default_persona
from assistant.core.prompt import BASE_SYSTEM_PROMPT, FEW_SHOT_EXAMPLES, persona_prompt
from assistant.llm.protocol import LLMResponse
from assistant.memory.service import MemoryService
from assistant.models import (
    Chat,
    ChatRequest,
    ChatState,
    Message,
    Persona,
    Role,
    StoredMessage,
    ToolCall,
)
from tests.fakes import FakeLLMProvider, InMemoryDatabase, InMemoryRetriever


def _persona() -> Persona:
    return Persona(id="p1", name="Test", system_prompt="You are helpful.")


def _state(persona: Persona, history: list[StoredMessage] | None = None) -> ChatState:
    return ChatState(
        chat=Chat(id="c1", persona_id=persona.id),
        persona=persona,
        history=history or [],
    )


def _builder(*sources: object, budget: int, reserved: int = 0) -> ContextBuilder:
    return ContextBuilder(
        sources=list(sources),  # type: ignore[arg-type]
        estimator=TokenEstimator(),
        budget_tokens=budget,
        reserved_output_tokens=reserved,
    )


def test_examples_are_short_and_labelled_as_illustrations() -> None:
    assert 2 <= FEW_SHOT_EXAMPLES.count("User:") <= 4
    assert "not memories" in FEW_SHOT_EXAMPLES
    assert "not facts about the user" in FEW_SHOT_EXAMPLES


def test_examples_are_core_data_and_never_part_of_the_persona() -> None:
    persona = default_persona()

    assert "User:" not in persona_prompt(persona)
    assert "illustrations" not in persona.system_prompt
    assert "illustrations" not in persona.personality


async def test_few_shot_source_is_droppable_and_sits_below_facts() -> None:
    items = await FewShotSource().collect(_state(_persona()), "Hello")

    assert len(items) == 1
    item = items[0]
    assert item.droppable is True
    assert item.message.role is Role.system
    assert item.message.content == FEW_SHOT_EXAMPLES
    assert BasePromptSource.priority > PersonaSource.priority > 80
    assert 80 > FewShotSource.priority > HistorySource.priority


async def test_few_shot_block_follows_the_persona_and_precedes_the_query() -> None:
    persona = _persona()

    request = await _builder(
        BasePromptSource(), PersonaSource(), FewShotSource(), budget=4096
    ).build(_state(persona), "Hello", tools=[])

    assert [(message.role, message.content) for message in request.messages] == [
        (Role.system, BASE_SYSTEM_PROMPT),
        (Role.system, persona_prompt(persona)),
        (Role.system, FEW_SHOT_EXAMPLES),
        (Role.user, "Hello"),
    ]


async def test_few_shot_is_dropped_before_recalled_facts_on_a_tight_budget() -> None:
    persona = _persona()
    retriever = InMemoryRetriever()
    await retriever.index_text(
        "fact-1", "likes green tea", {"kind": "fact", "persona_id": persona.id}
    )
    memory = MemoryService(retriever, load_settings().rag)
    estimator = TokenEstimator()
    mandatory = (
        estimator.estimate(BASE_SYSTEM_PROMPT)
        + estimator.estimate(persona_prompt(persona))
        + estimator.estimate("tea")
    )
    facts = await FactsSource(memory).collect(_state(persona), "tea")
    fact_cost = sum(estimator.estimate(item.message.content) for item in facts)

    request = await _builder(
        BasePromptSource(),
        PersonaSource(),
        FactsSource(memory),
        FewShotSource(),
        budget=mandatory + fact_cost,
    ).build(_state(persona), "tea", tools=[])

    contents = [message.content for message in request.messages]
    assert any("likes green tea" in content for content in contents)
    assert FEW_SHOT_EXAMPLES not in contents
    assert [message.role for message in request.messages] == [
        Role.system,
        Role.system,
        Role.system,
        Role.user,
    ]


async def _assistant(
    *,
    few_shot: bool,
    persona: Persona | None = None,
    llm: FakeLLMProvider | None = None,
) -> tuple[Assistant, FakeLLMProvider, InMemoryRetriever]:
    settings = load_settings(prompt={"few_shot_examples": few_shot})
    database = InMemoryDatabase()
    await database.upsert_persona(persona or _persona())
    provider = llm or FakeLLMProvider(reply="Hi")
    retriever = InMemoryRetriever()
    assistant = Assistant(
        settings=settings, llm=provider, database=database, retriever=retriever
    )
    return assistant, provider, retriever


async def test_assistant_sends_the_examples_by_default_and_omits_them_when_off() -> (
    None
):
    with_examples, llm_on, _ = await _assistant(few_shot=True)
    await with_examples.chat(ChatRequest(persona_id="p1", text="Hello"))
    messages_on = llm_on.requests[0].messages
    assert [message.role for message in messages_on] == [
        Role.system,
        Role.system,
        Role.system,
        Role.user,
    ]
    assert messages_on[2].content == FEW_SHOT_EXAMPLES
    await with_examples.close()

    without_examples, llm_off, _ = await _assistant(few_shot=False)
    await without_examples.chat(ChatRequest(persona_id="p1", text="Hello"))
    messages_off = llm_off.requests[0].messages
    assert [message.role for message in messages_off] == [
        Role.system,
        Role.system,
        Role.user,
    ]
    assert FEW_SHOT_EXAMPLES not in [message.content for message in messages_off]
    await without_examples.close()


async def test_few_shot_examples_do_not_degrade_options_tools_or_expressions() -> None:
    persona = Persona(
        id="p1",
        name="Test",
        system_prompt="You are helpful.",
        default_expression="neutral",
        expressions={"neutral": "neutral.png", "happy": "happy.png"},
    )
    call = ToolCall(
        id="t1", name="set_expression", arguments={"expression_id": "happy"}
    )

    def script() -> list[LLMResponse]:
        return [
            LLMResponse(message=Message(role=Role.assistant, tool_calls=[call])),
            LLMResponse(message=Message(role=Role.assistant, content="Yay!")),
        ]

    on, llm_on, _ = await _assistant(
        few_shot=True,
        persona=persona,
        llm=FakeLLMProvider(script=script(), tool_calling=True),
    )
    result_on = await on.chat(ChatRequest(persona_id="p1", text="hi"))
    off, llm_off, _ = await _assistant(
        few_shot=False,
        persona=persona,
        llm=FakeLLMProvider(script=script(), tool_calling=True),
    )
    result_off = await off.chat(ChatRequest(persona_id="p1", text="hi"))

    request_on = llm_on.requests[0]
    request_off = llm_off.requests[0]
    assert [spec.name for spec in request_on.tools] == [
        spec.name for spec in request_off.tools
    ]
    assert [spec.model_dump() for spec in request_on.tools] == [
        spec.model_dump() for spec in request_off.tools
    ]
    assert request_on.options.model_dump() == request_off.options.model_dump()
    assert result_on.expression == result_off.expression
    assert result_on.message.message.content == result_off.message.message.content
    await on.close()
    await off.close()


async def test_few_shot_examples_are_not_indexed_as_memories() -> None:
    assistant, _, retriever = await _assistant(few_shot=True)

    await assistant.chat(ChatRequest(persona_id="p1", text="Hello"))

    indexed = list(retriever.docs.values())
    assert indexed, "the turn should be indexed"
    assert all(metadata.get("kind") == "turn" for _, metadata in indexed)
    assert all("expected answering style" not in text for text, _ in indexed)
    await assistant.close()
