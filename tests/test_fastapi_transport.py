"""HTTP contract of the transport adapter, exercised over a real Unix socket.

The server runs in a background thread on ``ApiServer``'s UDS and ``httpx``
talks to it through its Unix-socket transport (ADR-023) — the same way the Qt
bridge will. Fakes replace the providers, so no model server is needed.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx

from assistant.adapters.fastapi.server import ApiServer
from assistant.api import Assistant
from assistant.config.settings import Settings, load_settings
from assistant.core.personas import DEFAULT_PERSONA_ID
from assistant.errors import ProviderTimeout
from assistant.llm.protocol import LLMRequest, LLMResponse
from assistant.models import GLOBAL_PERSONA_SCOPE
from tests.fakes import FakeLLMProvider, InMemoryDatabase, InMemoryRetriever

_STARTUP_TIMEOUT_SECONDS = 15.0


def _settings(socket_path: Path) -> Settings:
    return load_settings(transport={"socket_path": socket_path})


def _wait_until_serving(path: Path) -> None:
    """Block until the server accepts connections on ``path``."""
    deadline = time.monotonic() + _STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            probe.connect(str(path))
            return
        except OSError:
            time.sleep(0.02)
        finally:
            probe.close()
    raise AssertionError(f"The API did not start listening on {path}.")


@contextmanager
def _served(tmp_path: Path, llm: FakeLLMProvider | None = None) -> Iterator[Path]:
    """Run the adapter on a temporary socket and yield its path."""
    settings = _settings(tmp_path / "api.sock")
    provider = llm or FakeLLMProvider(reply="pong")

    async def factory() -> Assistant:
        assistant = Assistant(
            settings=settings,
            llm=provider,
            database=InMemoryDatabase(),
            retriever=InMemoryRetriever(),
        )
        await assistant.start()
        return assistant

    with ApiServer(settings, assistant_factory=factory) as server:
        thread = threading.Thread(target=server.run, name="api-server", daemon=True)
        thread.start()
        path = server.socket_path
        assert path is not None
        _wait_until_serving(path)
        try:
            yield path
        finally:
            server.shutdown()
            thread.join(timeout=_STARTUP_TIMEOUT_SECONDS)
            assert not thread.is_alive(), "The API server did not shut down."


@contextmanager
def _client(path: Path) -> Iterator[httpx.Client]:
    """Synchronous client over the Unix socket (keeps the tests linear)."""
    transport = httpx.HTTPTransport(uds=str(path))
    with httpx.Client(transport=transport, base_url="http://assistant") as client:
        yield client


class TimeoutLLM(FakeLLMProvider):
    """Provider that always times out, to exercise the error mapping."""

    async def generate(self, request: LLMRequest) -> LLMResponse:
        raise ProviderTimeout("The model took too long to answer.")


def test_health_reports_every_subsystem(tmp_path: Path) -> None:
    with _served(tmp_path) as path, _client(path) as client:
        response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["llm_ok"] is True
    assert body["database_ok"] is True
    assert body["retriever_ok"] is True


def test_chat_round_trip_returns_the_answer_and_persists_it(tmp_path: Path) -> None:
    with _served(tmp_path) as path, _client(path) as client:
        response = client.post(
            "/chat", json={"persona_id": DEFAULT_PERSONA_ID, "text": "ping"}
        )
        assert response.status_code == 200
        result = response.json()
        assert result["message"]["message"]["content"] == "pong"

        history = client.get(f"/chats/{result['chat_id']}/messages")

    assert history.status_code == 200
    contents = [entry["message"]["content"] for entry in history.json()]
    assert contents == ["ping", "pong"]


def test_the_seeded_persona_is_listed(tmp_path: Path) -> None:
    with _served(tmp_path) as path, _client(path) as client:
        response = client.get("/personas")

    assert response.status_code == 200
    assert [persona["id"] for persona in response.json()] == [DEFAULT_PERSONA_ID]


def test_a_chat_can_be_created_and_deleted(tmp_path: Path) -> None:
    with _served(tmp_path) as path, _client(path) as client:
        created = client.post("/chats", json={"persona_id": DEFAULT_PERSONA_ID})
        assert created.status_code == 201
        chat_id = created.json()["id"]

        listed = client.get("/chats")
        deleted = client.delete(f"/chats/{chat_id}")

    assert [chat["id"] for chat in listed.json()] == [chat_id]
    assert deleted.status_code == 204


def test_history_of_an_unknown_chat_is_empty(tmp_path: Path) -> None:
    with _served(tmp_path) as path, _client(path) as client:
        response = client.get("/chats/missing/messages")

    assert response.status_code == 200
    assert response.json() == []


def test_an_unknown_persona_maps_to_404(tmp_path: Path) -> None:
    with _served(tmp_path) as path, _client(path) as client:
        response = client.get("/personas/missing")

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_a_provider_timeout_maps_to_504(tmp_path: Path) -> None:
    with _served(tmp_path, TimeoutLLM()) as path, _client(path) as client:
        response = client.post(
            "/chat", json={"persona_id": DEFAULT_PERSONA_ID, "text": "ping"}
        )

    assert response.status_code == 504
    assert response.json()["code"] == "provider_timeout"


def test_empty_chat_text_maps_to_400(tmp_path: Path) -> None:
    with _served(tmp_path) as path, _client(path) as client:
        response = client.post(
            "/chat", json={"persona_id": DEFAULT_PERSONA_ID, "text": "   "}
        )

    assert response.status_code == 400
    assert response.json()["code"] == "invalid_request"


def test_a_malformed_body_maps_to_422(tmp_path: Path) -> None:
    with _served(tmp_path) as path, _client(path) as client:
        response = client.post("/chat", json={"text": "ping"})

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "invalid_request"
    assert "persona_id" in body["message"]


def test_a_persona_body_must_match_the_path_id(tmp_path: Path) -> None:
    with _served(tmp_path) as path, _client(path) as client:
        response = client.put(
            "/personas/other", json={"id": DEFAULT_PERSONA_ID, "name": "Ada"}
        )

    assert response.status_code == 400
    assert response.json()["code"] == "invalid_request"


def test_a_persona_can_be_saved_and_read_back(tmp_path: Path) -> None:
    with _served(tmp_path) as path, _client(path) as client:
        saved = client.put(
            "/personas/ada", json={"id": "ada", "name": "Ada", "personality": "calm"}
        )
        fetched = client.get("/personas/ada")
        deleted = client.delete("/personas/ada")

    assert saved.status_code == 200
    assert fetched.json()["name"] == "Ada"
    assert deleted.status_code == 204


def test_a_reserved_persona_id_is_rejected_over_http(tmp_path: Path) -> None:
    reserved = GLOBAL_PERSONA_SCOPE
    with _served(tmp_path) as path, _client(path) as client:
        saved = client.put(
            f"/personas/{reserved}", json={"id": reserved, "name": "Reserved"}
        )
        fetched = client.get(f"/personas/{reserved}")
        stored = client.post(
            "/memories", json={"text": "synthetic fact", "persona_id": reserved}
        )

    assert saved.status_code == 400
    assert saved.json()["code"] == "invalid_request"
    assert fetched.status_code == 404
    assert stored.status_code == 400
    assert stored.json()["code"] == "invalid_request"


def test_memories_can_be_stored_and_listed(tmp_path: Path) -> None:
    with _served(tmp_path) as path, _client(path) as client:
        created = client.post(
            "/memories", json={"text": "I like tea.", "persona_id": DEFAULT_PERSONA_ID}
        )
        listed = client.get("/memories", params={"persona_id": DEFAULT_PERSONA_ID})

        assert created.status_code == 201
        entries = listed.json()
        assert [entry["text"] for entry in entries] == ["I like tea."]

        deleted = client.delete(f"/memories/{entries[0]['id']}")

    assert deleted.status_code == 204


def test_the_socket_file_is_removed_after_shutdown(tmp_path: Path) -> None:
    path = tmp_path / "api.sock"

    with _served(tmp_path) as served_path:
        assert served_path == path
        assert path.exists()

    assert not path.exists()
