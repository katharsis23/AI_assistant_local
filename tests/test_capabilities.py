"""B5: ``LLMCapabilities`` is a declared contract consumed by the core.

Capabilities are read once at composition, drive the budget, the advertised tool
specs and the diagnostics report, and a provider that cannot report them
degrades to the conservative "no capabilities" snapshot instead of failing a
turn.
"""

from __future__ import annotations

import logging

import pytest

from assistant.config.settings import Settings, load_settings
from assistant.core.assistant import Assistant
from assistant.llm.protocol import LLMCapabilities
from assistant.models import ChatRequest, Persona
from tests.fakes import EchoTool, FakeLLMProvider, InMemoryDatabase, InMemoryRetriever


class BrokenCapabilitiesLLM(FakeLLMProvider):
    """Provider whose ``capabilities`` property fails (EC-02)."""

    @property
    def capabilities(self) -> LLMCapabilities:
        raise RuntimeError("capabilities unavailable")


def _assistant(
    llm: FakeLLMProvider,
    *,
    settings: Settings | None = None,
    tools: bool = False,
) -> Assistant:
    database = InMemoryDatabase()
    database.personas["p1"] = Persona(
        id="p1", name="Test", system_prompt="You are helpful."
    )
    return Assistant(
        settings=settings
        or load_settings(
            llm={"provider": "ollama", "model": "fake-model"},
            context={"context_budget_tokens": 8192, "reserved_output_tokens": 2048},
        ),
        llm=llm,
        database=database,
        retriever=InMemoryRetriever(),
        tools=[EchoTool()] if tools else (),
    )


async def test_capabilities_are_read_once_and_govern_the_turn() -> None:
    llm = FakeLLMProvider(
        reply="Hi",
        tool_calling=True,
        structured_output=True,
        streaming=True,
        context_window=4096,
    )
    assistant = _assistant(llm, tools=True)

    await assistant.chat(ChatRequest(persona_id="p1", text="Hello"))
    await assistant.chat(ChatRequest(persona_id="p1", text="Again"))
    report = assistant.diagnostics()

    assert llm.capability_reads == 1
    assert any(spec.name == "echo" for spec in llm.requests[0].tools)
    assert report.tool_calling is True
    assert report.structured_output is True
    assert report.streaming is True
    assert report.context_window == 4096
    # The declared window caps the budget resolved from the same snapshot.
    assert report.context_budget_tokens == 4096
    assert report.room_tokens == 2048
    await assistant.close()


async def test_capabilities_are_snapshotted_at_composition() -> None:
    llm = FakeLLMProvider(reply="Hi", tool_calling=False)
    assistant = _assistant(llm, tools=True)
    # A later change on the provider must not alter the composed application.
    llm.tool_calling = True

    await assistant.chat(ChatRequest(persona_id="p1", text="Hello"))

    assert llm.requests[0].tools == []
    assert assistant.diagnostics().tool_calling is False
    await assistant.close()


async def test_unreadable_capabilities_degrade_to_the_conservative_snapshot(
    caplog: pytest.LogCaptureFixture,
) -> None:
    llm = BrokenCapabilitiesLLM(reply="Hi")
    with caplog.at_level(logging.WARNING, logger="assistant.core"):
        assistant = _assistant(llm, tools=True)

    result = await assistant.chat(ChatRequest(persona_id="p1", text="Hello"))
    report = assistant.diagnostics()
    health = await assistant.health()

    assert result.message.message.content == "Hi"
    assert llm.requests[0].tools == []
    assert report.tool_calling is False
    assert report.structured_output is False
    assert report.context_window is None
    assert report.context_budget_tokens == 8192
    assert any("capabilit" in record.message.lower() for record in caplog.records)
    # ``health()`` stays a live probe: the broken property is reported, not hidden.
    assert health.llm_ok is False
    assert "llm" in health.details
    await assistant.close()
