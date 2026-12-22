"""Process-wide, validated settings loaded explicitly at startup.

``Settings`` is a Pydantic ``BaseSettings`` built once via :func:`load_settings`
(no import-time I/O; see ``CONFIGURATION.md`` and ADR-007).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    JsonConfigSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from assistant.models import GenerationOptions

# Default JSON configuration file, resolved relative to the repository root
# (src/assistant/config/settings.py -> parents[3]). Override with the
# ASSISTANT_CONFIG_FILE environment variable or ``load_settings(config_file=...)``.
_DEFAULT_CONFIG_FILE = Path(__file__).resolve().parents[3] / "config.json"
# DONT FORGET TO OVERRIDE to XDG_CONFIG_HOME / "assistant" / "config.json" (in the futur)


class LLMSettings(BaseModel):
    provider: str = "ollama"
    model: str = "llama3.1"
    api_key: SecretStr | None = None
    options: GenerationOptions = Field(default_factory=GenerationOptions)
    # Free-form, validated by each adapter's own model: a new provider never
    # changes this class (Open/Closed, ``CLASS_DIAGRAM.md`` §6).
    provider_config: dict[str, Any] = Field(default_factory=dict)


class DatabaseSettings(BaseModel):
    provider: str = "sqlite"
    path: Path = Path("data/assistant.db")
    provider_config: dict[str, Any] = Field(default_factory=dict)


class RagSettings(BaseModel):
    retriever: str = "rag"
    top_k: int = 5
    provider_config: dict[str, Any] = Field(default_factory=dict)


class ContextSettings(BaseModel):
    """Context window, history window and the output reserve (B2).

    The initial experiment values are an 8192-token window with a 2048-token
    reserve, so the answer cap (``llm.options.max_tokens`` defaults to the
    reserve) and the prompt room stay aligned. ``reserved_output_tokens`` must
    leave positive room for context, so a reserve that consumes the whole window
    is rejected at load time instead of failing every turn.
    """

    history_limit: int = Field(default=20, ge=0)
    context_budget_tokens: int = Field(default=8192, ge=1)
    reserved_output_tokens: int = Field(default=2048, ge=1)

    @model_validator(mode="after")
    def _reserve_leaves_room(self) -> ContextSettings:
        if self.reserved_output_tokens >= self.context_budget_tokens:
            raise ValueError(
                "reserved_output_tokens must be smaller than context_budget_tokens"
            )
        return self


class PromptSettings(BaseModel):
    """Prompt composition switches (B4).

    ``few_shot_examples`` toggles the core style examples block so a live A/B
    run can compare with and without it; the block lives in core, never in the
    database.
    """

    few_shot_examples: bool = True


class ToolsSettings(BaseModel):
    enabled: list[str] = Field(default_factory=list)
    modules: list[str] = Field(default_factory=list)
    max_iterations: int = 4
    markdown_output_dir: Path = Path("data/notes")


class TcpDebugSettings(BaseModel):
    """Explicit debugging opt-in; loopback only (ADR-023)."""

    host: str = "127.0.0.1"
    port: int = 8000


class TransportSettings(BaseModel):
    """Where uvicorn listens (ADR-023): a Unix domain socket by default.

    ``socket_path = None`` resolves to ``$XDG_RUNTIME_DIR/assistant/api.sock``
    (a per-user directory under the temporary directory when the variable is
    unset). ``socket_mode`` is enforced on the socket after bind.
    ``tcp_debug`` is the only way to open a TCP port and it refuses anything
    but a loopback host; nothing is exposed to the network by default.
    """

    socket_path: Path | None = None
    socket_mode: int = 0o600
    tcp_debug: TcpDebugSettings | None = None

    @field_validator("socket_mode", mode="before")
    @classmethod
    def _parse_socket_mode(cls, value: Any) -> int:
        """Accept ``384`` and the conventional octal spelling ``"0600"``."""
        if isinstance(value, str):
            try:
                value = int(value, 8)
            except ValueError:
                raise ValueError(
                    "socket_mode must be an octal file mode such as '0600'"
                ) from None
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("socket_mode must be an integer or an octal string")
        if not 0 < value <= 0o777:
            raise ValueError("socket_mode must be between 0o001 and 0o777")
        return value


class Settings(BaseSettings):
    """Root settings; groups follow ``CONFIGURATION.md`` (not finalised).

    Precedence (highest first): explicit overrides, environment variables
    (``ASSISTANT_*``), the JSON configuration file, then field defaults.
    """

    model_config = SettingsConfigDict(
        env_prefix="ASSISTANT_",
        env_nested_delimiter="__",
        extra="ignore",
    )

    llm: LLMSettings = Field(default_factory=LLMSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    rag: RagSettings = Field(default_factory=RagSettings)
    context: ContextSettings = Field(default_factory=ContextSettings)
    prompt: PromptSettings = Field(default_factory=PromptSettings)
    tools: ToolsSettings = Field(default_factory=ToolsSettings)
    transport: TransportSettings = Field(default_factory=TransportSettings)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Insert a JSON file source between env vars and secrets.

        The file is read once at startup; a missing file is tolerated so the
        defaults still apply.
        """
        sources: list[PydanticBaseSettingsSource] = [init_settings, env_settings]
        config_file = _resolve_config_file()
        if config_file is not None:
            sources.append(
                JsonConfigSettingsSource(settings_cls, json_file=str(config_file))
            )
        sources.append(file_secret_settings)
        return tuple(sources)


def _resolve_config_file() -> Path | None:
    """Return the JSON file to read at startup, or ``None`` if it is absent."""
    override = os.getenv("ASSISTANT_CONFIG_FILE")
    candidate = Path(override) if override else _DEFAULT_CONFIG_FILE
    return candidate if candidate.is_file() else None


def load_settings(config_file: str | Path | None = None, **overrides: Any) -> Settings:
    """Build and validate the settings once, at startup.

    Pass ``config_file`` to read a specific JSON document; otherwise the
    ``ASSISTANT_CONFIG_FILE`` environment variable or ``config.json`` at the
    repository root is used when present.
    """
    if config_file is None:
        return _apply_overrides(Settings(**overrides), overrides)

    path = Path(config_file)

    class _FileSettings(Settings):
        @classmethod
        def settings_customise_sources(
            cls,
            settings_cls: type[BaseSettings],
            init_settings: PydanticBaseSettingsSource,
            env_settings: PydanticBaseSettingsSource,
            dotenv_settings: PydanticBaseSettingsSource,
            file_secret_settings: PydanticBaseSettingsSource,
        ) -> tuple[PydanticBaseSettingsSource, ...]:
            return (
                init_settings,
                env_settings,
                JsonConfigSettingsSource(settings_cls, json_file=str(path)),
                file_secret_settings,
            )

    return _apply_overrides(_FileSettings(**overrides), overrides)


def _apply_overrides(settings: Settings, overrides: dict[str, Any]) -> Settings:
    """Let an explicit mapping override replace a whole group.

    pydantic-settings deep-merges nested dictionaries across sources, so a
    value from the JSON file would otherwise survive an explicit override:
    ``rag={"provider_config": {}}`` would keep the file's provider config.
    Explicit overrides have the highest precedence (``CONFIGURATION.md``), so
    each provided group is re-validated on its own and swapped in wholesale;
    keys the override omits fall back to the field defaults.
    """
    updates: dict[str, Any] = {}
    for key, value in overrides.items():
        current = getattr(settings, key, None)
        if isinstance(value, dict) and isinstance(current, BaseModel):
            updates[key] = type(current).model_validate(value)
    return settings.model_copy(update=updates) if updates else settings
