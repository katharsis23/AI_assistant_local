"""B2: validated parameters, aligned budget/max output and secret-free diagnostics."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from assistant.adapters.fastapi.app import create_app
from assistant.config.settings import ContextSettings, load_settings
from assistant.core.assistant import Assistant
from assistant.core.parameters import effective_budget, effective_options
from assistant.errors import ConfigError
from assistant.models import (
    ChatRequest,
    DiagnosticsReport,
    GenerationOptions,
    Persona,
)
from tests.fakes import FakeLLMProvider, InMemoryDatabase, InMemoryRetriever


def _assistant(
    *,
    provider: FakeLLMProvider | None = None,
    **settings_overrides: object,
) -> tuple[Assistant, FakeLLMProvider]:
    settings = load_settings(**settings_overrides)
    llm = provider or FakeLLMProvider(reply="Hi")
    database = InMemoryDatabase()
    database.personas["p1"] = Persona(
        id="p1", name="Test", system_prompt="You are helpful."
    )
    assistant = Assistant(
        settings=settings,
        llm=llm,
        database=database,
        retriever=InMemoryRetriever(),
    )
    return assistant, llm


# =========================================================================
# GenerationOptions and ContextSettings boundaries
# =========================================================================


def test_generation_options_defaults_match_the_initial_experiment() -> None:
    options = GenerationOptions()

    assert options.temperature == 0.7
    assert options.top_p == 1.0
    assert options.max_tokens is None
    assert options.stop == []


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"temperature": -0.01}, "temperature"),
        ({"temperature": 2.01}, "temperature"),
        ({"top_p": -0.01}, "top_p"),
        ({"top_p": 1.01}, "top_p"),
        ({"max_tokens": 0}, "max_tokens"),
        ({"max_tokens": -5}, "max_tokens"),
    ],
)
def test_generation_options_reject_out_of_range_values(
    values: dict[str, object], field: str
) -> None:
    with pytest.raises(ValidationError) as error:
        GenerationOptions.model_validate(values)

    assert field in str(error.value)


def test_generation_options_accept_the_boundary_values() -> None:
    options = GenerationOptions(temperature=0.0, top_p=0.0, max_tokens=1)

    assert options.temperature == 0.0
    assert options.top_p == 0.0
    assert options.max_tokens == 1
    assert GenerationOptions(temperature=2.0, top_p=1.0).temperature == 2.0


def test_load_settings_validates_llm_options() -> None:
    with pytest.raises(ValidationError):
        load_settings(llm={"options": {"temperature": 3.5}})


def test_context_defaults_align_the_reserve_with_the_window() -> None:
    # Field defaults, not load_settings(): the repository config.json may
    # override them locally.
    context = ContextSettings()

    assert context.context_budget_tokens == 8192
    assert context.reserved_output_tokens == 2048
    assert context.reserved_output_tokens < context.context_budget_tokens


@pytest.mark.parametrize("reserved", [8192, 9000])
def test_context_reserve_must_leave_room_for_context(reserved: int) -> None:
    with pytest.raises(ValidationError):
        load_settings(
            context={
                "context_budget_tokens": 8192,
                "reserved_output_tokens": reserved,
            }
        )


def test_context_reserve_just_below_the_budget_is_accepted() -> None:
    settings = load_settings(
        context={"context_budget_tokens": 100, "reserved_output_tokens": 99}
    )

    assert settings.context.reserved_output_tokens == 99


# =========================================================================
# Effective budget and effective options
# =========================================================================


def test_effective_budget_uses_the_configured_values_without_a_window() -> None:
    budget = effective_budget(
        context_budget_tokens=8192, reserved_output_tokens=2048, context_window=None
    )

    assert budget.context_budget_tokens == 8192
    assert budget.room_tokens == 6144


def test_effective_budget_is_capped_by_a_declared_provider_window() -> None:
    budget = effective_budget(
        context_budget_tokens=8192, reserved_output_tokens=2048, context_window=4096
    )

    assert budget.context_budget_tokens == 4096
    assert budget.room_tokens == 2048


def test_effective_budget_larger_window_does_not_raise_the_configured_budget() -> None:
    budget = effective_budget(
        context_budget_tokens=4096, reserved_output_tokens=1024, context_window=32768
    )

    assert budget.context_budget_tokens == 4096


def test_effective_budget_rejects_a_window_without_room_for_context() -> None:
    with pytest.raises(ConfigError) as error:
        effective_budget(
            context_budget_tokens=8192,
            reserved_output_tokens=2048,
            context_window=2048,
        )

    assert error.value.code == "invalid_config"


def test_effective_options_defaults_max_tokens_to_the_reserve() -> None:
    options = effective_options(
        GenerationOptions(temperature=0.4), reserved_output_tokens=512
    )

    assert options.max_tokens == 512
    assert options.temperature == 0.4


def test_effective_options_caps_a_larger_configured_max_tokens() -> None:
    options = effective_options(
        GenerationOptions(max_tokens=4096), reserved_output_tokens=512
    )

    assert options.max_tokens == 512


def test_effective_options_keeps_a_smaller_configured_max_tokens() -> None:
    options = effective_options(
        GenerationOptions(max_tokens=128), reserved_output_tokens=512
    )

    assert options.max_tokens == 128


def test_effective_options_never_mutates_the_configured_settings() -> None:
    configured = GenerationOptions(max_tokens=None)

    effective = effective_options(configured, reserved_output_tokens=512)

    assert configured.max_tokens is None
    assert effective is not configured


# =========================================================================
# Wiring: budget, pipeline and diagnostics
# =========================================================================


async def test_a_declared_provider_window_caps_the_budget_and_the_request() -> None:
    assistant, llm = _assistant(
        provider=FakeLLMProvider(reply="Hi", context_window=4096),
        llm={"provider": "ollama", "model": "fake"},
        context={"context_budget_tokens": 8192, "reserved_output_tokens": 2048},
    )

    await assistant.chat(ChatRequest(persona_id="p1", text="Hello"))
    report = assistant.diagnostics()

    assert report.context_budget_tokens == 4096
    assert report.room_tokens == 2048
    assert llm.requests[0].options.max_tokens == 2048
    await assistant.close()


def test_a_window_without_room_fails_composition() -> None:
    with pytest.raises(ConfigError):
        _assistant(provider=FakeLLMProvider(context_window=1024))


async def test_configured_max_tokens_is_capped_by_the_reserve_in_the_request() -> None:
    assistant, llm = _assistant(
        llm={
            "provider": "ollama",
            "model": "fake",
            "options": {"max_tokens": 9000},
        },
        context={"context_budget_tokens": 8192, "reserved_output_tokens": 2048},
    )

    await assistant.chat(ChatRequest(persona_id="p1", text="Hello"))

    assert llm.requests[0].options.max_tokens == 2048
    await assistant.close()


def test_diagnostics_reports_the_effective_configuration_without_secrets() -> None:
    assistant, _ = _assistant(
        llm={
            "provider": "ollama",
            "model": "fake-model",
            "api_key": "super-secret-key",
            "options": {"temperature": 0.4, "max_tokens": None},
        },
        context={"context_budget_tokens": 8192, "reserved_output_tokens": 2048},
    )

    report = assistant.diagnostics()

    assert isinstance(report, DiagnosticsReport)
    assert report.llm_provider == "ollama"
    assert report.llm_model == "fake-model"
    assert report.api_key_configured is True
    assert report.max_output_tokens == 2048
    assert report.options.max_tokens == 2048
    assert report.options.temperature == 0.4
    assert report.context_budget_tokens == 8192
    assert report.reserved_output_tokens == 2048
    assert report.room_tokens == 6144
    assert report.history_limit == 20
    assert report.few_shot_examples is True
    serialized = report.model_dump_json()
    assert "super-secret-key" not in serialized
    assert '"api_key"' not in serialized


def test_diagnostics_endpoint_returns_the_report_without_secrets() -> None:
    settings = load_settings(
        llm={"provider": "ollama", "model": "fake-model", "api_key": "top-secret"}
    )

    async def factory() -> Assistant:
        assistant = Assistant(
            settings=settings,
            llm=FakeLLMProvider(reply="pong"),
            database=InMemoryDatabase(),
            retriever=InMemoryRetriever(),
        )
        await assistant.start()
        return assistant

    app = create_app(settings, assistant_factory=factory)
    with TestClient(app) as client:  # type: ignore[arg-type]
        response = client.get("/diagnostics")

    assert response.status_code == 200
    body = response.json()
    assert body["llm_model"] == "fake-model"
    assert body["api_key_configured"] is True
    assert body["max_output_tokens"] == body["options"]["max_tokens"]
    assert "top-secret" not in response.text
