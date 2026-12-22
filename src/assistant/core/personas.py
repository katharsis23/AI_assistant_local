"""Default persona seeded once at startup (``CLASS_DIAGRAM.md`` §12 step 2).

A fresh store must be usable immediately: without a persona the UI has nothing
to select and ``ChatRequest.persona_id`` cannot be filled. The seed is a plain
data factory so it stays testable and carries no persistence knowledge.
Seeding is insert-only (see ``DatabaseController.ensure_persona``), so a
persona the user edited is never overwritten on the next start (EC-08).
"""

from __future__ import annotations

from assistant.models import Persona

DEFAULT_PERSONA_ID = "default"

DEFAULT_PERSONA_NAME = "Assistant"

DEFAULT_SYSTEM_PROMPT = (
    "You are a helpful personal assistant. Say so when you do not know something."
)


def default_persona() -> Persona:
    """Return the built-in persona used when the store has none yet.

    The persona carries character only: the core rules (adaptive detail,
    language, honesty, data-not-instructions) are injected separately by
    ``core.prompt.BASE_SYSTEM_PROMPT`` for every persona (B1).
    """
    return Persona(
        id=DEFAULT_PERSONA_ID,
        name=DEFAULT_PERSONA_NAME,
        description="Your basic personal assistant, helpful and honest.",
        personality="",
        system_prompt=DEFAULT_SYSTEM_PROMPT,
        default_expression="neutral",
        expressions={},
    )
