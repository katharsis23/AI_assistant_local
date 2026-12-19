"""A2 lifecycle: each owned resource closes once, failures stay isolated.

``Assistant.close()`` delegates to one ``AsyncExitStack``: every provider is
closed exactly once, a failing closer never blocks the others, a repeat close
is a no-op, and a failed startup closes whatever the composition root already
created.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pytest

from assistant import bootstrap
from assistant.api import Assistant, build_assistant
from assistant.config.settings import Settings, load_settings
from assistant.errors import StorageError
from assistant.registry import (
    DatabaseProviderName,
    LLMProviderName,
    RetrieverName,
)
from tests.fakes import FakeLLMProvider, InMemoryDatabase, InMemoryRetriever


class CountingLLM(FakeLLMProvider):
    """``FakeLLMProvider`` that logs and counts its ``aclose`` calls."""

    def __init__(self, log: list[str], *, fail: bool = False) -> None:
        super().__init__(reply="ok")
        self._log = log
        self._fail = fail
        self.closes = 0

    async def aclose(self) -> None:
        self.closes += 1
        self._log.append("llm")
        await super().aclose()
        if self._fail:
            raise RuntimeError("llm close failed")


class CountingDatabase(InMemoryDatabase):
    def __init__(self, log: list[str]) -> None:
        super().__init__()
        self._log = log
        self.closes = 0

    async def aclose(self) -> None:
        self.closes += 1
        self._log.append("database")
        await super().aclose()


class CountingRetriever(InMemoryRetriever):
    def __init__(self, log: list[str]) -> None:
        super().__init__()
        self._log = log
        self.closes = 0

    async def aclose(self) -> None:
        self.closes += 1
        self._log.append("retriever")
        await super().aclose()


class SlowCloseLLM(FakeLLMProvider):
    """Waits inside ``aclose`` so the test can cancel the close mid-way."""

    def __init__(self, log: list[str], started: asyncio.Event) -> None:
        super().__init__(reply="ok")
        self._log = log
        self._started = started
        self.release = asyncio.Event()

    async def aclose(self) -> None:
        self._log.append("llm")
        self._started.set()
        await self.release.wait()


def _assistant(
    log: list[str], *, llm: CountingLLM | None = None
) -> tuple[CountingLLM, CountingDatabase, CountingRetriever, Assistant]:
    provider = llm or CountingLLM(log)
    database = CountingDatabase(log)
    retriever = CountingRetriever(log)
    assistant = Assistant(
        settings=load_settings(),
        llm=provider,
        database=database,
        retriever=retriever,
    )
    return provider, database, retriever, assistant


async def test_close_closes_each_resource_exactly_once() -> None:
    log: list[str] = []
    llm, database, retriever, assistant = _assistant(log)

    await assistant.close()

    assert (llm.closes, retriever.closes, database.closes) == (1, 1, 1)
    assert log == ["llm", "retriever", "database"]


async def test_repeat_close_is_a_no_op() -> None:
    log: list[str] = []
    llm, database, retriever, assistant = _assistant(log)

    await assistant.close()
    await assistant.close()

    assert (llm.closes, retriever.closes, database.closes) == (1, 1, 1)
    assert log == ["llm", "retriever", "database"]


async def test_a_failing_closer_does_not_block_the_others() -> None:
    log: list[str] = []
    llm = CountingLLM(log, fail=True)
    _, database, retriever, assistant = _assistant(log, llm=llm)

    with pytest.raises(RuntimeError, match="llm close failed"):
        await assistant.close()

    assert (llm.closes, retriever.closes, database.closes) == (1, 1, 1)
    assert log == ["llm", "retriever", "database"]

    # The stack is drained, so a later close neither retries nor raises.
    await assistant.close()
    assert (llm.closes, retriever.closes, database.closes) == (1, 1, 1)


async def test_cancelling_close_still_runs_the_remaining_closers() -> None:
    log: list[str] = []
    started = asyncio.Event()
    llm = SlowCloseLLM(log, started)
    database = CountingDatabase(log)
    retriever = CountingRetriever(log)
    assistant = Assistant(
        settings=load_settings(), llm=llm, database=database, retriever=retriever
    )

    task = asyncio.create_task(assistant.close())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert log == ["llm", "retriever", "database"]
    assert (retriever.closes, database.closes) == (1, 1)
    # The interrupted closer is not retried; a repeat close is a no-op.
    await assistant.close()
    assert log == ["llm", "retriever", "database"]


# =========================================================================
# Composition root: partial startup cleanup
# =========================================================================


def _settings(tmp_path: Path) -> Settings:
    return load_settings(
        llm={"provider": "ollama", "model": "fake-model"},
        database={"provider": "sqlite", "path": tmp_path / "assistant.db"},
        rag={"retriever": "rag", "top_k": 5, "provider_config": {}},
        tools={"enabled": [], "modules": []},
    )


def _register_fakes(
    monkeypatch: pytest.MonkeyPatch, log: list[str], *, fail_llm: bool = False
) -> tuple[CountingLLM, CountingDatabase, CountingRetriever]:
    llm = CountingLLM(log, fail=fail_llm)
    database = CountingDatabase(log)
    retriever = CountingRetriever(log)
    monkeypatch.setitem(
        bootstrap.LLM_REGISTRY, LLMProviderName.ollama, lambda _settings: llm
    )
    monkeypatch.setitem(
        bootstrap.DATABASE_REGISTRY,
        DatabaseProviderName.sqlite,
        lambda _settings: database,
    )
    monkeypatch.setitem(
        bootstrap.RETRIEVER_REGISTRY, RetrieverName.rag, lambda _settings: retriever
    )
    return llm, database, retriever


async def test_a_failed_composition_closes_the_providers_it_built(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log: list[str] = []
    llm, database, retriever = _register_fakes(monkeypatch, log)

    def explode(_settings: Settings) -> InMemoryRetriever:
        raise RuntimeError("retriever exploded")

    monkeypatch.setitem(bootstrap.RETRIEVER_REGISTRY, RetrieverName.rag, explode)

    with pytest.raises(RuntimeError, match="retriever exploded"):
        await build_assistant(_settings(tmp_path))

    assert (llm.closes, database.closes, retriever.closes) == (1, 1, 0)
    assert log == ["database", "llm"]


async def test_a_failed_startup_closes_each_resource_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log: list[str] = []
    llm, database, retriever = _register_fakes(monkeypatch, log)

    async def failing_start(self: Assistant) -> None:
        raise StorageError("startup failed")

    monkeypatch.setattr(Assistant, "start", failing_start)

    with pytest.raises(StorageError, match="startup failed"):
        await build_assistant(_settings(tmp_path))

    assert (llm.closes, retriever.closes, database.closes) == (1, 1, 1)
    assert log == ["llm", "retriever", "database"]


async def test_a_failing_cleanup_does_not_hide_the_startup_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    log: list[str] = []
    llm, database, retriever = _register_fakes(monkeypatch, log, fail_llm=True)

    async def failing_start(self: Assistant) -> None:
        raise StorageError("startup failed")

    monkeypatch.setattr(Assistant, "start", failing_start)

    with (
        caplog.at_level(logging.ERROR, logger="assistant.core"),
        pytest.raises(StorageError, match="startup failed"),
    ):
        await build_assistant(_settings(tmp_path))

    assert (llm.closes, retriever.closes, database.closes) == (1, 1, 1)
    assert "cleanup after a failed startup" in caplog.text
