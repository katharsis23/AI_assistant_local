"""Public API exports and the ASGI app factory."""

from __future__ import annotations

from fastapi.testclient import TestClient

from assistant.adapters.fastapi.app import create_app
from assistant.api import Assistant
from assistant.config.settings import load_settings
from tests.fakes import FakeLLMProvider, InMemoryDatabase, InMemoryRetriever


def _create_app() -> object:
    settings = load_settings()

    async def factory() -> Assistant:
        assistant = Assistant(
            settings=settings,
            llm=FakeLLMProvider(reply="pong"),
            database=InMemoryDatabase(),
            retriever=InMemoryRetriever(),
        )
        await assistant.start()
        return assistant

    return create_app(settings, assistant_factory=factory)


def test_public_api_exports() -> None:
    import assistant.api as api

    for name in (
        "Assistant",
        "build_assistant",
        "ChatRequest",
        "CreateChatRequest",
        "ErrorResponse",
        "TransportError",
        "ConfigError",
    ):
        assert hasattr(api, name)


def test_health_endpoint() -> None:
    app = _create_app()

    with TestClient(app) as client:  # type: ignore[arg-type]
        response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert set(body) >= {"llm_ok", "database_ok", "retriever_ok", "details"}


def test_the_facade_is_published_by_the_lifespan() -> None:
    app = _create_app()

    with TestClient(app) as client:  # type: ignore[arg-type]
        personas = client.get("/personas")

    assert personas.status_code == 200
    assert len(personas.json()) == 1


def test_a_request_before_startup_is_a_typed_error() -> None:
    app = _create_app()

    # Without the context manager the lifespan never runs, so no facade exists.
    response = TestClient(app).get("/health")  # type: ignore[arg-type]

    assert response.status_code == 500
    assert response.json()["code"] == "config_error"
