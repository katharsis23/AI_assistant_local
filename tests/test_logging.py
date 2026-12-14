"""The standard-library logging facade: tags, levels and previews."""

from __future__ import annotations

import logging

import pytest

from assistant.logging import (
    LOG_LEVEL_ENV,
    LOG_TAGS,
    LogModel,
    configure_logging,
    get_logger,
    preview,
)


def test_log_model_accepts_a_registered_tag() -> None:
    event = LogModel(tag="llm", info="request sent")

    assert event.error is None


def test_log_model_rejects_an_unknown_tag() -> None:
    with pytest.raises(ValueError, match="Unknown log tag"):
        LogModel(tag="telepathy", info="?")


def test_get_logger_uses_the_tag_namespace() -> None:
    assert get_logger("database").name == "assistant.database"
    assert all(get_logger(tag).name == f"assistant.{tag}" for tag in LOG_TAGS)


def test_get_logger_rejects_an_unknown_tag() -> None:
    with pytest.raises(ValueError, match="Unknown log tag"):
        get_logger("telepathy")


def test_configure_logging_is_idempotent_and_reads_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = logging.getLogger()
    assistant_logger = logging.getLogger("assistant")
    previous_handlers = list(root.handlers)
    previous_level = root.level
    previous_assistant_level = assistant_logger.level
    monkeypatch.setenv(LOG_LEVEL_ENV, "DEBUG")
    try:
        configure_logging()
        configure_logging()

        ours = [
            handler
            for handler in root.handlers
            if getattr(handler, "_assistant_handler", False)
        ]
        assert len(ours) == 1
        assert root.level == logging.DEBUG
        assert get_logger("server").isEnabledFor(logging.DEBUG)
    finally:
        root.setLevel(previous_level)
        assistant_logger.setLevel(previous_assistant_level)
        for handler in list(root.handlers):
            if handler not in previous_handlers:
                root.removeHandler(handler)


def test_preview_escapes_newlines_and_truncates() -> None:
    assert preview("a\nb") == "a\\nb"

    truncated = preview("x" * 20, limit=10)

    assert truncated.startswith("x" * 10)
    assert truncated.endswith("(20 chars)")
