"""Contract of the transport-independent client over a real Unix socket.

The server runs in a background thread on ``ApiServer``'s UDS; ``ClientAdapter``
talks to it with ``httpx`` (ADR-023/ADR-026). Fakes replace the providers, so no
model server is needed, and the tests assert that DTOs round-trip and that the
shared ``{code, message}`` envelope is mapped back to typed errors.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

import pytest

from assistant.adapters.client import ClientAdapter
from assistant.adapters.fastapi.server import ApiServer
from assistant.api import (
    Assistant,
    Chat,
    ChatRequest,
    ChatResult,
    DiagnosticsReport,
    HealthReport,
    Persona,
    StoredMessage,
    StreamEventType,
)
from assistant.config.settings import Settings, load_settings
from assistant.core.personas import DEFAULT_PERSONA_ID
from assistant.errors import (
    InvalidRequest,
    NotFound,
    ProviderTimeout,
    TransportError,
    UnsupportedCapability,
)
from assistant.llm.protocol import LLMRequest, LLMResponse
from tests.fakes import FakeLLMProvider, InMemoryDatabase, InMemoryRetriever

_STARTUP_TIMEOUT_SECONDS = 15.0


class TimeoutLLM(FakeLLMProvider):
    """Provider that always times out, to exercise the error mapping."""

    async def generate(self, request: LLMRequest) -> LLMResponse:
        raise ProviderTimeout("The model took too long to answer.")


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


@asynccontextmanager
async def _client(path: Path) -> AsyncIterator[ClientAdapter]:
    async with ClientAdapter(path) as client:
        yield client


async def test_health_returns_a_report(tmp_path: Path) -> None:
    with _served(tmp_path) as path:
        async with _client(path) as client:
            report = await client.health()

    assert isinstance(report, HealthReport)
    assert report.llm_ok is True
    assert report.database_ok is True
    assert report.retriever_ok is True


async def test_diagnostics_returns_the_effective_configuration(tmp_path: Path) -> None:
    with _served(tmp_path) as path:
        async with _client(path) as client:
            report = await client.diagnostics()

    assert isinstance(report, DiagnosticsReport)
    assert report.llm_provider == "ollama"
    assert report.api_key_configured is False
    assert report.max_output_tokens == report.reserved_output_tokens
    assert report.context_budget_tokens > report.reserved_output_tokens
    assert report.room_tokens == (
        report.context_budget_tokens - report.reserved_output_tokens
    )
    assert '"api_key"' not in report.model_dump_json()


async def test_chat_round_trip_returns_typed_dtos(tmp_path: Path) -> None:
    with _served(tmp_path) as path:
        async with _client(path) as client:
            result = await client.chat(
                ChatRequest(persona_id=DEFAULT_PERSONA_ID, text="ping")
            )
            history = await client.get_history(result.chat_id)

    assert isinstance(result, ChatResult)
    assert isinstance(result.message, StoredMessage)
    assert result.message.message.content == "pong"
    assert [entry.message.content for entry in history] == ["ping", "pong"]
    assert all(isinstance(entry, StoredMessage) for entry in history)


async def test_chats_can_be_created_listed_and_deleted(tmp_path: Path) -> None:
    with _served(tmp_path) as path:
        async with _client(path) as client:
            chat = await client.create_chat(DEFAULT_PERSONA_ID)
            listed = await client.list_chats()
            await client.delete_chat(chat.id)
            remaining = await client.list_chats()

    assert isinstance(chat, Chat)
    assert [item.id for item in listed] == [chat.id]
    assert remaining == []


async def test_personas_can_be_read_saved_and_deleted(tmp_path: Path) -> None:
    with _served(tmp_path) as path:
        async with _client(path) as client:
            seeded = await client.list_personas()
            default = await client.get_persona(DEFAULT_PERSONA_ID)
            saved = await client.save_persona(
                Persona(id="ada", name="Ada", personality="calm")
            )
            fetched = await client.get_persona("ada")
            await client.delete_persona("ada")

    assert [item.id for item in seeded] == [DEFAULT_PERSONA_ID]
    assert isinstance(default, Persona)
    assert isinstance(saved, Persona)
    assert fetched.name == "Ada"


async def test_memories_can_be_stored_listed_and_deleted(tmp_path: Path) -> None:
    with _served(tmp_path) as path:
        async with _client(path) as client:
            entry = await client.remember("I like tea.", DEFAULT_PERSONA_ID)
            listed = await client.list_memories(DEFAULT_PERSONA_ID)
            await client.delete_memory(entry.id)
            remaining = await client.list_memories()

    assert [item.text for item in listed] == ["I like tea."]
    assert remaining == []


async def test_an_unknown_persona_raises_not_found(tmp_path: Path) -> None:
    with _served(tmp_path) as path:
        async with _client(path) as client:
            with pytest.raises(NotFound) as excinfo:
                await client.get_persona("missing")

    assert excinfo.value.code == "not_found"


async def test_a_provider_timeout_raises_provider_timeout(tmp_path: Path) -> None:
    with _served(tmp_path, TimeoutLLM()) as path:
        async with _client(path) as client:
            with pytest.raises(ProviderTimeout):
                await client.chat(
                    ChatRequest(persona_id=DEFAULT_PERSONA_ID, text="ping")
                )


async def test_invalid_chat_text_raises_invalid_request(tmp_path: Path) -> None:
    with _served(tmp_path) as path:
        async with _client(path) as client:
            with pytest.raises(InvalidRequest):
                await client.chat(
                    ChatRequest(persona_id=DEFAULT_PERSONA_ID, text="   ")
                )


async def test_an_unreachable_socket_raises_transport_error(tmp_path: Path) -> None:
    async with _client(tmp_path / "missing.sock") as client:
        with pytest.raises(TransportError):
            await client.health()


async def test_chat_stream_round_trip_returns_typed_events(tmp_path: Path) -> None:
    llm = FakeLLMProvider(reply="hello world", streaming=True, chunk_size=4)
    with _served(tmp_path, llm) as path:
        async with _client(path) as client:
            stream = await client.chat_stream(
                ChatRequest(persona_id=DEFAULT_PERSONA_ID, text="ping")
            )
            events = [event async for event in stream]

    deltas = "".join(
        event.text for event in events if event.type is StreamEventType.delta
    )
    assert deltas == "hello world"
    final = events[-1]
    assert final.type is StreamEventType.done
    assert final.result is not None
    assert final.result.message.message.content == "hello world"
    assert final.result.chat_id


async def test_chat_stream_maps_unsupported_capability_to_a_typed_error(
    tmp_path: Path,
) -> None:
    with _served(tmp_path) as path:
        async with _client(path) as client:
            with pytest.raises(UnsupportedCapability) as excinfo:
                await client.chat_stream(
                    ChatRequest(persona_id=DEFAULT_PERSONA_ID, text="ping")
                )

    assert excinfo.value.code == "unsupported_capability"
