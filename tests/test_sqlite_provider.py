"""SQLite provider: schema, CRUD, cascades and corruption handling.

These are provider-level tests (SQL is private to the module), so they touch
only the :class:`~assistant.persistence.protocol.DatabaseProvider` contract plus
the storage guarantees documented in ``PERSISTENCE.md``.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from assistant.config.settings import Settings, load_settings
from assistant.errors import StorageError
from assistant.models import MemoryEntry, Message, Persona, Role, ToolCall
from assistant.persistence.protocol import DatabaseProvider
from assistant.persistence.sqlite import SQLiteProvider


def _settings(path: Path) -> Settings:
    return load_settings(database={"provider": "sqlite", "path": path})


@pytest.fixture
async def provider(tmp_path: Path) -> AsyncIterator[SQLiteProvider]:
    instance = SQLiteProvider(_settings(tmp_path / "assistant.db"))
    await instance.init_schema()
    try:
        yield instance
    finally:
        await instance.aclose()


def _persona(persona_id: str = "p1", name: str = "Ada") -> Persona:
    return Persona(
        id=persona_id,
        name=name,
        description="A helpful assistant.",
        personality="calm",
        system_prompt="Be nice.",
        default_expression="neutral",
        expressions={"happy": "happy.png", "sad": "sad.png"},
    )


async def test_provider_satisfies_the_contract(tmp_path: Path) -> None:
    instance = SQLiteProvider(_settings(tmp_path / "assistant.db"))

    assert isinstance(instance, DatabaseProvider)
    await instance.aclose()


async def test_init_schema_is_idempotent_and_creates_the_file(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "assistant.db"
    instance = SQLiteProvider(_settings(path))
    try:
        await instance.init_schema()
        await instance.init_schema()
        assert await instance.list_personas() == []
    finally:
        await instance.aclose()

    assert path.is_file()


async def test_persona_round_trip_includes_expressions(
    provider: SQLiteProvider,
) -> None:
    persona = _persona()

    assert await provider.upsert_persona(persona) == persona
    assert await provider.get_persona("p1") == persona
    assert await provider.list_personas() == [persona]

    updated = persona.model_copy(update={"name": "Grace", "expressions": {}})
    assert await provider.upsert_persona(updated) == updated
    assert await provider.get_persona("p1") == updated
    assert len(await provider.list_personas()) == 1


async def test_missing_persona_is_none(provider: SQLiteProvider) -> None:
    assert await provider.get_persona("nope") is None


async def test_delete_persona_removes_it(provider: SQLiteProvider) -> None:
    await provider.upsert_persona(_persona())

    await provider.delete_persona("p1")

    assert await provider.get_persona("p1") is None
    assert await provider.list_personas() == []


async def test_chat_and_history_round_trip(provider: SQLiteProvider) -> None:
    await provider.upsert_persona(_persona())
    chat = await provider.create_chat("p1")

    assert await provider.get_chat(chat.id) == chat
    assert await provider.list_chats() == [chat]

    first = await provider.add_message(
        chat.id, Message(role=Role.user, content="Hello")
    )
    second = await provider.add_message(
        chat.id, Message(role=Role.assistant, content="Hi!")
    )

    assert first.id != second.id
    history = await provider.get_messages(chat.id)
    assert [stored.message.role for stored in history] == [Role.user, Role.assistant]
    assert [stored.message.content for stored in history] == ["Hello", "Hi!"]
    assert all(stored.created_at.tzinfo is not None for stored in history)


async def test_history_limit_returns_the_latest_messages(
    provider: SQLiteProvider,
) -> None:
    await provider.upsert_persona(_persona())
    chat = await provider.create_chat("p1")
    for index in range(5):
        await provider.add_message(
            chat.id, Message(role=Role.user, content=f"m{index}")
        )

    history = await provider.get_messages(chat.id, limit=2)

    assert [stored.message.content for stored in history] == ["m3", "m4"]


async def test_tool_calls_and_ids_survive_a_round_trip(
    provider: SQLiteProvider,
) -> None:
    await provider.upsert_persona(_persona())
    chat = await provider.create_chat("p1")
    await provider.add_message(
        chat.id,
        Message(
            role=Role.assistant,
            content="",
            tool_calls=[ToolCall(id="call-1", name="echo", arguments={"text": "hi"})],
        ),
    )
    await provider.add_message(
        chat.id, Message(role=Role.tool, content="hi", tool_call_id="call-1")
    )

    history = await provider.get_messages(chat.id)

    assert history[0].message.tool_calls == [
        ToolCall(id="call-1", name="echo", arguments={"text": "hi"})
    ]
    assert history[1].message.tool_call_id == "call-1"


async def test_unknown_chat_has_empty_history(provider: SQLiteProvider) -> None:
    """EC-03: an empty history is data, not an error."""

    assert await provider.get_messages("nope") == []


async def test_message_in_unknown_chat_is_a_storage_error(
    provider: SQLiteProvider,
) -> None:
    with pytest.raises(StorageError):
        await provider.add_message("nope", Message(role=Role.user, content="Hello"))


async def test_delete_chat_removes_its_messages(provider: SQLiteProvider) -> None:
    await provider.upsert_persona(_persona())
    chat = await provider.create_chat("p1")
    await provider.add_message(chat.id, Message(role=Role.user, content="Hello"))

    await provider.delete_chat(chat.id)

    assert await provider.get_chat(chat.id) is None
    assert await provider.get_messages(chat.id) == []
    assert await provider.list_chats() == []


async def test_deleting_a_persona_cascades_to_chats_messages_and_facts(
    provider: SQLiteProvider,
) -> None:
    await provider.upsert_persona(_persona())
    chat = await provider.create_chat("p1")
    await provider.add_message(chat.id, Message(role=Role.user, content="Hello"))
    await provider.upsert_memory_entry(
        MemoryEntry(id="m1", persona_id="p1", text="likes tea")
    )

    await provider.delete_persona("p1")

    assert await provider.get_chat(chat.id) is None
    assert await provider.get_messages(chat.id) == []
    assert await provider.list_memory_entries("p1") == []


async def test_memory_entries_are_filtered_by_persona(
    provider: SQLiteProvider,
) -> None:
    await provider.upsert_persona(_persona())
    await provider.upsert_persona(_persona("p2", "Grace"))
    global_entry = MemoryEntry(id="g1", persona_id=None, text="the sky is blue")
    own_entry = MemoryEntry(id="m1", persona_id="p1", text="likes tea")
    other_entry = MemoryEntry(id="m2", persona_id="p2", text="likes coffee")

    for entry in (global_entry, own_entry, other_entry):
        assert await provider.upsert_memory_entry(entry) == entry

    assert await provider.list_memory_entries() == [
        global_entry,
        own_entry,
        other_entry,
    ]
    assert await provider.list_memory_entries("p1") == [own_entry]
    assert await provider.list_memory_entries("p2") == [other_entry]


async def test_memory_entry_upsert_updates_the_text(provider: SQLiteProvider) -> None:
    await provider.upsert_persona(_persona())
    entry = MemoryEntry(id="m1", persona_id="p1", text="likes tea")
    await provider.upsert_memory_entry(entry)

    updated = entry.model_copy(update={"text": "likes green tea"})
    await provider.upsert_memory_entry(updated)

    assert await provider.list_memory_entries("p1") == [updated]


async def test_delete_memory_entry(provider: SQLiteProvider) -> None:
    await provider.upsert_persona(_persona())
    await provider.upsert_memory_entry(
        MemoryEntry(id="m1", persona_id="p1", text="likes tea")
    )

    await provider.delete_memory_entry("m1")

    assert await provider.list_memory_entries() == []


async def test_data_survives_reopening(tmp_path: Path) -> None:
    path = tmp_path / "assistant.db"
    first = SQLiteProvider(_settings(path))
    try:
        await first.init_schema()
        await first.upsert_persona(_persona())
        chat = await first.create_chat("p1")
        await first.add_message(chat.id, Message(role=Role.user, content="Hello"))
    finally:
        await first.aclose()

    second = SQLiteProvider(_settings(path))
    try:
        await second.init_schema()
        assert await second.get_persona("p1") == _persona()
        history = await second.get_messages(chat.id)
    finally:
        await second.aclose()

    assert [stored.message.content for stored in history] == ["Hello"]


async def test_newer_schema_version_is_rejected(tmp_path: Path) -> None:
    """EC-07: never silently modify storage written by a newer build."""

    path = tmp_path / "assistant.db"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version = 99")

    instance = SQLiteProvider(_settings(path))
    try:
        with pytest.raises(StorageError):
            await instance.list_personas()
    finally:
        await instance.aclose()


async def test_corrupted_json_column_is_a_storage_error(tmp_path: Path) -> None:
    """EC-07: corrupted rows surface as ``StorageError``, not ``ValueError``."""

    path = tmp_path / "assistant.db"
    instance = SQLiteProvider(_settings(path))
    try:
        await instance.init_schema()
        await instance.upsert_persona(_persona())
        with sqlite3.connect(path) as connection:
            connection.execute(
                "UPDATE personas SET expressions = ? WHERE id = ?", ("not json", "p1")
            )

        with pytest.raises(StorageError):
            await instance.get_persona("p1")
    finally:
        await instance.aclose()


async def test_concurrent_appends_are_serialised(provider: SQLiteProvider) -> None:
    await provider.upsert_persona(_persona())
    chat = await provider.create_chat("p1")

    stored = await asyncio.gather(
        *(
            provider.add_message(chat.id, Message(role=Role.user, content=f"m{i}"))
            for i in range(10)
        )
    )

    assert len({message.id for message in stored}) == 10
    assert len(await provider.get_messages(chat.id, limit=50)) == 10
