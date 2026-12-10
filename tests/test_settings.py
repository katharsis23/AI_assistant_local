"""Settings loading: JSON file source, env precedence and API key handling."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import SecretStr

from assistant.config.settings import load_settings


def test_defaults_load() -> None:
    settings = load_settings()
    assert settings.llm.provider == "ollama"
    assert settings.llm.api_key is None


def test_json_file_is_read(tmp_path: Path) -> None:
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps({"llm": {"provider": "remote", "api_key": "top-secret"}}),
        encoding="utf-8",
    )

    settings = load_settings(config_file=config)

    assert settings.llm.provider == "remote"
    assert isinstance(settings.llm.api_key, SecretStr)
    assert settings.llm.api_key.get_secret_value() == "top-secret"


def test_env_overrides_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"llm": {"provider": "remote"}}), encoding="utf-8")
    monkeypatch.setenv("ASSISTANT_LLM__PROVIDER", "ollama")

    settings = load_settings(config_file=config)

    assert settings.llm.provider == "ollama"
