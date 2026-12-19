"""A5 scope isolation: a persona can never claim the global memory scope.

``__global__`` is the internal scope global facts are indexed under (EC-16), so
a persona with the same id would both receive global facts as its own and write
facts into the global scope. Every create/update path rejects the reserved ids,
and records written before that rule are reported at startup instead of being
deleted silently.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from assistant.api import Assistant, build_assistant
from assistant.config.settings import load_settings
from assistant.errors import InvalidRequest
from assistant.memory.service import GLOBAL_PERSONA_SCOPE, MemoryService
from assistant.models import MemoryEntry, Persona
from assistant.persistence.controller import DatabaseController
from assistant.persistence.sqlite import SQLiteProvider
from tests.fakes import FakeLLMProvider, InMemoryDatabase, InMemoryRetriever


def _persona(persona_id: str) -> Persona:
    return Persona(id=persona_id, name="Persona", system_prompt="Be brief.")


def _assistant(database: InMemoryDatabase, retriever: InMemoryRetriever) -> Assistant:
    return Assistant(
        settings=load_settings(),
        llm=FakeLLMProvider(reply="ok"),
        database=database,
        retriever=retriever,
    )


# =========================================================================
# Reserved ids are rejected on every create/update path
# =========================================================================


async def test_saving_a_persona_with_the_reserved_id_is_rejected() -> None:
    database = InMemoryDatabase()
    assistant = _assistant(database, InMemoryRetriever())

    with pytest.raises(InvalidRequest, match="reserved"):
        await assistant.save_persona(_persona(GLOBAL_PERSONA_SCOPE))

    assert await database.get_persona(GLOBAL_PERSONA_SCOPE) is None
    await assistant.close()


async def test_the_controller_rejects_the_reserved_id_on_save_and_seed() -> None:
    database = InMemoryDatabase()
    controller = DatabaseController(database)

    with pytest.raises(InvalidRequest, match="reserved"):
        await controller.save_persona(_persona(GLOBAL_PERSONA_SCOPE))
    with pytest.raises(InvalidRequest, match="reserved"):
        await controller.ensure_persona(_persona(GLOBAL_PERSONA_SCOPE))

    assert database.personas == {}


async def test_remembering_a_fact_for_the_reserved_scope_is_rejected() -> None:
    retriever = InMemoryRetriever()
    database = InMemoryDatabase()
    assistant = _assistant(database, retriever)

    with pytest.raises(InvalidRequest, match="reserved"):
        await assistant.remember("synthetic fact", GLOBAL_PERSONA_SCOPE)

    assert retriever.docs == {}
    assert await database.list_memory_entries() == []
    await assistant.close()


async def test_memory_service_rejects_the_reserved_scope() -> None:
    retriever = InMemoryRetriever()
    service = MemoryService(retriever, load_settings().rag)

    with pytest.raises(InvalidRequest, match="reserved"):
        await service.remember_fact("synthetic fact", GLOBAL_PERSONA_SCOPE)

    assert retriever.docs == {}


async def test_a_memory_entry_scoped_to_the_reserved_id_is_rejected() -> None:
    database = InMemoryDatabase()
    controller = DatabaseController(database)
    entry = MemoryEntry(
        id="fact-1", persona_id=GLOBAL_PERSONA_SCOPE, text="synthetic fact"
    )

    with pytest.raises(InvalidRequest, match="reserved"):
        await controller.save_memory_entry(entry)

    assert await database.list_memory_entries() == []


# =========================================================================
# Global facts stay shared, persona facts stay private
# =========================================================================


async def test_persona_facts_do_not_leak_and_global_facts_reach_every_persona() -> None:
    retriever = InMemoryRetriever()
    database = InMemoryDatabase()
    await database.upsert_persona(_persona("persona-a"))
    await database.upsert_persona(_persona("persona-b"))
    assistant = _assistant(database, retriever)

    shared = await assistant.remember("synthetic global fact")
    private = await assistant.remember("synthetic fact for a", "persona-a")

    service = MemoryService(retriever, load_settings().rag)
    facts_a = await service.recall_facts("synthetic fact", "persona-a")
    facts_b = await service.recall_facts("synthetic fact", "persona-b")

    assert {chunk.id for chunk in facts_a} == {shared.id, private.id}
    assert {chunk.id for chunk in facts_b} == {shared.id}
    await assistant.close()


# =========================================================================
# Audit of records written before the rule
# =========================================================================


async def test_the_controller_audits_reserved_records_without_deleting_them() -> None:
    database = InMemoryDatabase()
    database.personas[GLOBAL_PERSONA_SCOPE] = _persona(GLOBAL_PERSONA_SCOPE)
    database.memories["fact-1"] = MemoryEntry(
        id="fact-1", persona_id=GLOBAL_PERSONA_SCOPE, text="synthetic fact"
    )
    controller = DatabaseController(database)

    findings = await controller.audit_reserved_scopes()

    assert len(findings) == 2
    assert all(GLOBAL_PERSONA_SCOPE in finding for finding in findings)
    assert GLOBAL_PERSONA_SCOPE in database.personas
    assert "fact-1" in database.memories


async def test_startup_reports_a_legacy_reserved_persona_and_keeps_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings = load_settings(
        database={"provider": "sqlite", "path": tmp_path / "assistant.db"}
    )
    legacy = SQLiteProvider(settings)
    try:
        await legacy.init_schema()
        await legacy.upsert_persona(_persona(GLOBAL_PERSONA_SCOPE))
    finally:
        await legacy.aclose()

    with caplog.at_level(logging.WARNING, logger="assistant.core"):
        assistant = await build_assistant(settings)
    try:
        personas = await assistant.list_personas()
    finally:
        await assistant.close()

    assert GLOBAL_PERSONA_SCOPE in {persona.id for persona in personas}
    assert "reserved" in caplog.text
    assert GLOBAL_PERSONA_SCOPE in caplog.text
