"""Tests for the Qt bridge's DTO<->JSON helpers.

The bridge imports PySide6, so this module is skipped when the Qt runtime is
absent. ``AssistantClient`` is covered without Qt in ``test_qt_client.py``.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from assistant.adapters.qt.bridge import _dump, _error_payload, _parse
from assistant.api import Chat, InvalidRequest, NotFound, Persona


def test_parse_round_trips_a_persona() -> None:
    persona = Persona(id="ada", name="Ada", expressions={"happy": "/tmp/a.png"})
    assert _parse(Persona, persona.model_dump_json()) == persona


def test_parse_rejects_malformed_json_as_invalid_request() -> None:
    with pytest.raises(InvalidRequest):
        _parse(Persona, "{not json}")


def test_parse_rejects_a_wrong_shape_as_invalid_request() -> None:
    with pytest.raises(InvalidRequest):
        _parse(Persona, "{}")


def test_dump_serialises_a_list_for_qml() -> None:
    personas = [Persona(id="ada", name="Ada"), Persona(id="bea", name="Bea")]
    payload = _dump(personas)
    assert '"ada"' in payload
    assert '"bea"' in payload


def test_dump_serialises_datetime_fields_as_strings() -> None:
    chat = Chat(id="c1", persona_id="ada")
    payload = _dump(chat)
    assert '"created_at"' in payload
    assert '"chat_id"' not in payload


def test_error_payload_carries_the_stable_code() -> None:
    payload = _error_payload(NotFound("missing"))
    assert '"code":"not_found"' in payload
    assert '"message":"missing"' in payload
