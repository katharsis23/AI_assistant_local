"""Console logging for the assistant (standard library only).

Loggers are named ``assistant.<tag>``, so every line names its subsystem without
a custom handler, formatter or JSON encoder: ``configure_logging`` installs one
plain ``StreamHandler`` and modules only borrow a logger with
:func:`get_logger`. Entry points (the FastAPI runner) call
``configure_logging``; library modules never configure logging on import.

Privacy: ``INFO`` lines carry metadata (paths, counts, durations, error codes)
and never prompts, message bodies or secrets. ``ASSISTANT_LOG_LEVEL=DEBUG`` adds
truncated prompt/reply previews and per-operation timings; it is meant for a
local debugging session, not for shared logs.
"""

from __future__ import annotations

import logging
import os
from typing import Final, TextIO

from pydantic import BaseModel, Field, field_validator

#: Subsystems allowed to log. Add a tag here before using it in ``get_logger``.
LOG_TAGS: Final[tuple[str, ...]] = (
    "server",
    "transport",
    "core",
    "llm",
    "database",
    "retriever",
    "tools",
)

#: Environment variable that selects the level (``DEBUG``, ``INFO``, ... ).
LOG_LEVEL_ENV: Final = "ASSISTANT_LOG_LEVEL"

_LOG_FORMAT: Final = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_DATE_FORMAT: Final = "%H:%M:%S"
_HANDLER_MARKER: Final = "_assistant_handler"
_ROOT_LOGGER: Final = "assistant"


class LogModel(BaseModel):
    """Structure of one structured log event (tags are validated)."""

    tag: str = Field(..., description="The log tag, e.g. 'llm', 'database', etc.")
    info: str = Field(..., description="The log message.")
    error: str | None = Field(
        None, description="Optional error message if this log is an error."
    )

    @field_validator("tag")
    @classmethod
    def tag_must_be_known(cls, value: str) -> str:
        return _validate_tag(value)


def _validate_tag(tag: str) -> str:
    """Reject a tag that is not registered in :data:`LOG_TAGS`."""
    if tag not in LOG_TAGS:
        known = ", ".join(LOG_TAGS)
        raise ValueError(f"Unknown log tag {tag!r}; expected one of: {known}.")
    return tag


def get_logger(tag: str) -> logging.Logger:
    """Return the logger for a known subsystem (``assistant.<tag>``)."""
    return logging.getLogger(f"{_ROOT_LOGGER}.{_validate_tag(tag)}")


def configure_logging(
    level: str | int | None = None, *, stream: TextIO | None = None
) -> None:
    """Install the console handler and set the level (idempotent).

    ``level`` falls back to ``ASSISTANT_LOG_LEVEL`` and then ``INFO``; an
    unknown name is treated as ``INFO`` so a typo in the environment cannot
    stop the server. Repeated calls update the existing handler instead of
    stacking duplicates, which matters for tests and the uvicorn reload path.

    ``httpx`` and ``httpcore`` are raised to ``WARNING``: the ``transport``
    logger already reports every API call, so their request lines would only
    duplicate it.
    """
    numeric = _resolve_level(level)
    root = logging.getLogger()
    handler = next(
        (item for item in root.handlers if getattr(item, _HANDLER_MARKER, False)),
        None,
    )
    if handler is None:
        handler = logging.StreamHandler(stream)
        setattr(handler, _HANDLER_MARKER, True)
        handler.setFormatter(logging.Formatter(_LOG_FORMAT, datefmt=_DATE_FORMAT))
        root.addHandler(handler)
    handler.setLevel(numeric)
    root.setLevel(numeric)
    logging.getLogger(_ROOT_LOGGER).setLevel(numeric)
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _resolve_level(level: str | int | None) -> int:
    """Turn a level name or number into a numeric level."""
    if isinstance(level, int):
        return level
    raw = level or os.getenv(LOG_LEVEL_ENV) or "INFO"
    numeric = logging.getLevelNamesMapping().get(str(raw).strip().upper())
    return numeric if numeric is not None else logging.INFO


def preview(value: object, *, limit: int = 500) -> str:
    """Return a one-line, truncated preview for ``DEBUG`` logs.

    Strings are shown as-is (newlines escaped) so a prompt or a reply stays
    readable on one line; other values use ``repr``. The caller must guard the
    call with ``logger.isEnabledFor(logging.DEBUG)`` when building the value is
    expensive.
    """
    text = value if isinstance(value, str) else repr(value)
    text = text.replace("\r", "\\r").replace("\n", "\\n")
    if len(text) <= limit:
        return text
    return f"{text[:limit]}… ({len(text)} chars)"
