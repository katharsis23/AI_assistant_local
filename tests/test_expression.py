"""Expression selection: the ``set_expression`` tool and the safe fallback."""

from __future__ import annotations

from assistant.core.expression import ExpressionResolver
from assistant.models import Persona
from assistant.tools.expression import (
    SET_EXPRESSION_TOOL,
    SetExpressionArgs,
    SetExpressionTool,
)
from tests.fakes import make_tool_context


async def test_set_expression_tool_accepts_a_declared_expression() -> None:
    tool = SetExpressionTool(
        Persona(
            id="p1",
            name="Test",
            expressions={"neutral": "neutral.png", "happy": "happy.png"},
        )
    )

    result = await tool.execute(
        SetExpressionArgs(expression_id="happy"), make_tool_context()
    )

    assert result.ok is True
    assert "happy" in (result.output or "")


async def test_set_expression_tool_rejects_an_unknown_expression() -> None:
    tool = SetExpressionTool(
        Persona(id="p1", name="Test", expressions={"neutral": "neutral.png"})
    )

    result = await tool.execute(
        SetExpressionArgs(expression_id="angry"), make_tool_context()
    )

    assert result.ok is False
    assert "angry" in (result.error or "")
    assert "neutral" in (result.error or "")


def test_set_expression_tool_name_is_stable() -> None:
    tool = SetExpressionTool(Persona(id="p1", name="Test"))

    assert tool.name == SET_EXPRESSION_TOOL == "set_expression"


def test_resolver_returns_the_requested_expression() -> None:
    persona = Persona(
        id="p1",
        name="Test",
        default_expression="neutral",
        expressions={"neutral": "neutral.png", "happy": "happy.png"},
    )

    event = ExpressionResolver().resolve(persona, "happy")

    assert event.expression_id == "happy"
    assert event.image_ref == "happy.png"
    assert event.fallback_used is False


def test_resolver_falls_back_to_the_default_for_an_unknown_expression() -> None:
    persona = Persona(
        id="p1",
        name="Test",
        default_expression="neutral",
        expressions={"neutral": "neutral.png"},
    )

    event = ExpressionResolver().resolve(persona, "angry")

    assert event.expression_id == "neutral"
    assert event.image_ref == "neutral.png"
    assert event.fallback_used is True


def test_resolver_uses_the_default_without_a_request() -> None:
    persona = Persona(
        id="p1",
        name="Test",
        default_expression="neutral",
        expressions={"neutral": "neutral.png"},
    )

    event = ExpressionResolver().resolve(persona, None)

    assert event.expression_id == "neutral"
    assert event.image_ref == "neutral.png"
    assert event.fallback_used is False


def test_resolver_reports_no_image_without_a_mapping() -> None:
    persona = Persona(id="p1", name="Test")

    event = ExpressionResolver().resolve(persona, None)

    assert event.expression_id == "neutral"
    assert event.image_ref is None
    assert event.fallback_used is False
