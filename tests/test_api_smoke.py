"""Public API exports and the ASGI app factory."""

from __future__ import annotations

import logging

import pytest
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


def test_unexpected_errors_are_logged_and_typed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = _create_app()

    async def boom(_request: object) -> None:
        raise RuntimeError("boom")

    with TestClient(app, raise_server_exceptions=False) as client:  # type: ignore[arg-type]
        app.state.assistant.chat = boom  # type: ignore[method-assign]
        with caplog.at_level(logging.ERROR, logger="assistant.server"):
            response = client.post(
                "/chat", json={"persona_id": "default", "text": "hello"}
            )

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "internal_error"
    assert "RuntimeError: boom" in body["message"]
    assert response.headers["X-Request-ID"] in body["message"]
    assert "POST /chat failed" in caplog.text
    assert "RuntimeError: boom" in caplog.text


def test_a_request_before_startup_is_a_typed_error() -> None:
    app = _create_app()

    # Without the context manager the lifespan never runs, so no facade exists.
    response = TestClient(app).get("/health")  # type: ignore[arg-type]

    assert response.status_code == 500
    assert response.json()["code"] == "config_error"
