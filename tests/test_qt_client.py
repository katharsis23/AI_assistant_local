"""Contract tests for the Qt adapter's transport-independent client.

``AssistantClient`` talks to a real ``ApiServer`` over a temporary Unix socket,
the same way the Qt bridge will, with the provider fakes so no model is needed.
The client imports no Qt, so these tests run on a server-only install.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from assistant.adapters.fastapi.server import ApiServer
from assistant.adapters.qt.client import AssistantClient, _error_from
from assistant.api import (
    Assistant,
    AssistantError,
    ChatRequest,
    CreateChatRequest,
    InvalidRequest,
    NotFound,
    Persona,
    ProviderTimeout,
    RememberRequest,
    TransportError,
)
from assistant.config.settings import Settings, load_settings
from assistant.core.personas import DEFAULT_PERSONA_ID
from assistant.llm.protocol import LLMRequest, LLMResponse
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


class TimeoutLLM(FakeLLMProvider):
    """Provider that always times out, to exercise error mapping."""

    async def generate(self, request: LLMRequest) -> LLMResponse:
        raise ProviderTimeout("The model took too long to answer.")


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("invalid_request", InvalidRequest),
        ("not_found", NotFound),
        ("provider_timeout", ProviderTimeout),
        ("transport_error", TransportError),
    ],
)
def test_known_error_codes_map_to_typed_errors(
    code: str, expected: type[AssistantError]
) -> None:
    response = httpx.Response(400, json={"code": code, "message": "boom"})
    error = _error_from(response)
    assert type(error) is expected
    assert error.message == "boom"


def test_an_unknown_error_code_is_preserved() -> None:
    response = httpx.Response(418, json={"code": "teapot", "message": "short"})
    error = _error_from(response)
    assert type(error) is AssistantError
    assert error.code == "teapot"
    assert error.message == "short"


async def test_health_reports_every_subsystem(tmp_path: Path) -> None:
    with _served(tmp_path) as path:
        async with AssistantClient(socket_path=path) as client:
            report = await client.health()

    assert report.llm_ok is True
    assert report.database_ok is True
    assert report.retriever_ok is True


async def test_chat_round_trip_and_nested_history(tmp_path: Path) -> None:
    with _served(tmp_path) as path:
        async with AssistantClient(socket_path=path) as client:
            request = ChatRequest(persona_id=DEFAULT_PERSONA_ID, text="ping")
            result = await client.chat(request)
            history = await client.get_history(result.chat_id, 50)

    assert result.message.message.content == "pong"
    assert result.message.message.role == "assistant"
    assert [entry.message.content for entry in history] == ["ping", "pong"]
    assert [entry.message.role for entry in history] == ["user", "assistant"]
    assert all(entry.chat_id == result.chat_id for entry in history)


async def test_chat_create_list_and_delete(tmp_path: Path) -> None:
    with _served(tmp_path) as path:
        async with AssistantClient(socket_path=path) as client:
            chat = await client.create_chat(
                CreateChatRequest(persona_id=DEFAULT_PERSONA_ID)
            )
            listed = await client.list_chats()
            await client.delete_chat(chat.id)
            remaining = await client.list_chats()

    assert chat.persona_id == DEFAULT_PERSONA_ID
    assert [entry.id for entry in listed] == [chat.id]
    assert remaining == []


async def test_persona_save_get_and_delete(tmp_path: Path) -> None:
    with _served(tmp_path) as path:
        async with AssistantClient(socket_path=path) as client:
            persona = Persona(id="ada", name="Ada", personality="calm")
            saved = await client.save_persona(persona)
            fetched = await client.get_persona("ada")
            await client.delete_persona("ada")
            with pytest.raises(NotFound):
                await client.get_persona("ada")

    assert saved.name == "Ada"
    assert fetched.id == "ada"


async def test_memory_remember_list_and_delete(tmp_path: Path) -> None:
    with _served(tmp_path) as path:
        async with AssistantClient(socket_path=path) as client:
            entry = await client.remember(
                RememberRequest(text="I like tea.", persona_id=DEFAULT_PERSONA_ID)
            )
            listed = await client.list_memories(DEFAULT_PERSONA_ID)
            await client.delete_memory(entry.id)
            remaining = await client.list_memories()

    assert [memory.text for memory in listed] == ["I like tea."]
    assert remaining == []


async def test_unknown_persona_maps_to_not_found(tmp_path: Path) -> None:
    with _served(tmp_path) as path:
        async with AssistantClient(socket_path=path) as client:
            with pytest.raises(NotFound):
                await client.get_persona("missing")


async def test_provider_timeout_is_typed(tmp_path: Path) -> None:
    with _served(tmp_path, TimeoutLLM()) as path:
        async with AssistantClient(socket_path=path) as client:
            with pytest.raises(ProviderTimeout):
                await client.chat(
                    ChatRequest(persona_id=DEFAULT_PERSONA_ID, text="ping")
                )


async def test_blank_text_maps_to_invalid_request(tmp_path: Path) -> None:
    with _served(tmp_path) as path:
        async with AssistantClient(socket_path=path) as client:
            with pytest.raises(InvalidRequest):
                await client.chat(
                    ChatRequest(persona_id=DEFAULT_PERSONA_ID, text="   ")
                )


async def test_missing_socket_raises_transport_error_with_a_hint(
    tmp_path: Path,
) -> None:
    client = AssistantClient(socket_path=tmp_path / "absent.sock")
    try:
        with pytest.raises(TransportError) as caught:
            await client.health()
    finally:
        await client.aclose()

    assert "python -m assistant.adapters.fastapi" in caught.value.message


async def test_malformed_body_maps_to_assistant_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = AssistantClient(base_url="http://assistant")

    async def fake_send(method: str, path: str, **kwargs: object) -> httpx.Response:
        return httpx.Response(200, content=b"not json")

    monkeypatch.setattr(client, "_send", fake_send)
    try:
        with pytest.raises(AssistantError) as caught:
            await client.health()
    finally:
        await client.aclose()

    assert "malformed" in caught.value.message
