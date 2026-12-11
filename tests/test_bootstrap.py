"""Startup lifecycle: explicit schema init and default-persona seed (ADR-024)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from assistant.api import Assistant, build_assistant
from assistant.config.settings import Settings, load_settings
from assistant.core.personas import DEFAULT_PERSONA_ID, default_persona
from assistant.errors import StorageError


def _settings(path: Path) -> Settings:
    return load_settings(database={"provider": "sqlite", "path": path})


async def test_build_assistant_migrates_the_store(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "assistant.db"
    assistant = await build_assistant(_settings(path))

    await assistant.close()

    assert path.is_file()


async def test_build_assistant_seeds_the_default_persona(tmp_path: Path) -> None:
    assistant = await build_assistant(_settings(tmp_path / "assistant.db"))
    try:
        personas = await assistant.list_personas()
    finally:
        await assistant.close()

    assert [persona.id for persona in personas] == [DEFAULT_PERSONA_ID]
    assert personas[0].name == default_persona().name


async def test_seeding_is_idempotent_and_keeps_user_edits(tmp_path: Path) -> None:
    settings = _settings(tmp_path / "assistant.db")
    first = await build_assistant(settings)
    edited = default_persona().model_copy(update={"name": "Ada"})
    await first.save_persona(edited)
    await first.close()

    second = await build_assistant(settings)
    try:
        personas = await second.list_personas()
    finally:
        await second.close()

    assert [persona.id for persona in personas] == [DEFAULT_PERSONA_ID]
    assert personas[0].name == "Ada"


async def test_a_store_with_a_newer_schema_fails_startup(tmp_path: Path) -> None:
    path = tmp_path / "assistant.db"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version = 999")

    with pytest.raises(StorageError):
        await build_assistant(_settings(path))


async def test_a_failed_startup_closes_the_facade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "assistant.db"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version = 999")

    closed: list[bool] = []
    original_close = Assistant.close

    async def record_close(self: Assistant) -> None:
        closed.append(True)
        await original_close(self)

    monkeypatch.setattr(Assistant, "close", record_close)

    with pytest.raises(StorageError):
        await build_assistant(_settings(path))

    assert closed == [True]
