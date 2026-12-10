"""Public API exports and FastAPI transport smoke test."""

from __future__ import annotations

from fastapi.testclient import TestClient

from assistant.adapters.fastapi.app import create_app
from assistant.config.settings import load_settings


def test_public_api_exports() -> None:
    import assistant.api as api

    for name in ("Assistant", "build_assistant", "ChatRequest", "ConfigError"):
        assert hasattr(api, name)


def test_health_endpoint() -> None:
    app = create_app(load_settings())

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert set(body) >= {"llm_ok", "database_ok", "retriever_ok", "details"}
