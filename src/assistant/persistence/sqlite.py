"""SQLite database provider (``CLASS_DIAGRAM.md`` §12 step 2).

This is the only module that knows the storage engine: the schema, the
migration guard and every SQL statement live here, and the core only sees
:class:`~assistant.persistence.protocol.DatabaseProvider` (``PERSISTENCE.md``,
DEV_RULES rule 3).

Design notes (ADR-021):

* the standard-library ``sqlite3`` module is synchronous, so every operation
  runs in a worker thread through ``asyncio.to_thread``; the provider stays
  fully ``async`` without adding a dependency;
* one connection is opened lazily and shared, and every access is serialised by
  an ``asyncio.Lock``. That keeps ``check_same_thread=False`` safe and makes the
  per-chat message sequence gap-free;
* ``PRAGMA user_version`` carries the schema version. A database written by a
  newer build is refused instead of being modified (EC-07);
* deleting a persona cascades to its chats, their messages and its memory
  entries, so deleted records cannot reappear (EC-11).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any, TypeVar
from uuid import uuid4

from pydantic import ValidationError

from assistant.config.settings import Settings
from assistant.errors import StorageError
from assistant.logging import get_logger
from assistant.models import (
    Chat,
    MemoryEntry,
    Message,
    Persona,
    Role,
    StoredMessage,
    ToolCall,
)
from assistant.persistence.protocol import DatabaseProvider

logger = get_logger("database")

T = TypeVar("T")

# Schema version understood by this build. Bump it and append a migration.
_SCHEMA_VERSION = 1

_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS personas (
    id                 TEXT PRIMARY KEY,
    name               TEXT NOT NULL,
    description         TEXT NOT NULL DEFAULT '',
    personality         TEXT NOT NULL DEFAULT '',
    system_prompt       TEXT NOT NULL DEFAULT '',
    default_expression  TEXT NOT NULL DEFAULT 'neutral',
    expressions         TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS chats (
    id          TEXT PRIMARY KEY,
    persona_id  TEXT NOT NULL REFERENCES personas (id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS chats_persona_idx ON chats (persona_id);

CREATE TABLE IF NOT EXISTS messages (
    id            TEXT PRIMARY KEY,
    chat_id       TEXT NOT NULL REFERENCES chats (id) ON DELETE CASCADE,
    seq           INTEGER NOT NULL,
    role          TEXT NOT NULL,
    content       TEXT NOT NULL DEFAULT '',
    tool_calls    TEXT NOT NULL DEFAULT '[]',
    tool_call_id  TEXT,
    created_at    TEXT NOT NULL,
    UNIQUE (chat_id, seq)
);

CREATE TABLE IF NOT EXISTS memory_entries (
    id          TEXT PRIMARY KEY,
    persona_id  TEXT REFERENCES personas (id) ON DELETE CASCADE,
    text        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS memory_entries_persona_idx ON memory_entries (persona_id);
"""

# Index ``n`` upgrades a database from version ``n`` to ``n + 1``.
_MIGRATIONS: tuple[str, ...] = (_SCHEMA_V1,)

_SQL_UPSERT_PERSONA = """
INSERT INTO personas (
    id, name, description, personality, system_prompt, default_expression, expressions
) VALUES (?, ?, ?, ?, ?, ?, ?)
ON CONFLICT (id) DO UPDATE SET
    name = excluded.name,
    description = excluded.description,
    personality = excluded.personality,
    system_prompt = excluded.system_prompt,
    default_expression = excluded.default_expression,
    expressions = excluded.expressions
"""

_SQL_SELECT_PERSONA = """
SELECT id, name, description, personality, system_prompt,
       default_expression, expressions
FROM personas WHERE id = ?
"""

_SQL_SELECT_PERSONAS = """
SELECT id, name, description, personality, system_prompt,
       default_expression, expressions
FROM personas ORDER BY rowid
"""

_SQL_DELETE_PERSONA = "DELETE FROM personas WHERE id = ?"

_SQL_INSERT_CHAT = "INSERT INTO chats (id, persona_id, created_at) VALUES (?, ?, ?)"

_SQL_SELECT_CHAT = "SELECT id, persona_id, created_at FROM chats WHERE id = ?"

_SQL_SELECT_CHATS = (
    "SELECT id, persona_id, created_at FROM chats ORDER BY created_at DESC, rowid DESC"
)

_SQL_DELETE_CHAT = "DELETE FROM chats WHERE id = ?"

_SQL_INSERT_MESSAGE = """
INSERT INTO messages (id, chat_id, seq, role, content, tool_calls, tool_call_id,
                      created_at)
VALUES (
    ?, ?,
    (SELECT COALESCE(MAX(seq), 0) + 1 FROM messages WHERE chat_id = ?),
    ?, ?, ?, ?, ?
)
"""

_SQL_SELECT_MESSAGES = """
SELECT id, chat_id, role, content, tool_calls, tool_call_id, created_at
FROM messages WHERE chat_id = ? ORDER BY seq DESC LIMIT ?
"""

_SQL_UPSERT_MEMORY_ENTRY = """
INSERT INTO memory_entries (id, persona_id, text, created_at)
VALUES (?, ?, ?, ?)
ON CONFLICT (id) DO UPDATE SET
    persona_id = excluded.persona_id,
    text = excluded.text
"""

_SQL_SELECT_MEMORY_ENTRIES = """
SELECT id, persona_id, text, created_at FROM memory_entries
ORDER BY created_at, rowid
"""

_SQL_SELECT_MEMORY_ENTRIES_BY_PERSONA = """
SELECT id, persona_id, text, created_at FROM memory_entries
WHERE persona_id = ? ORDER BY created_at, rowid
"""

_SQL_DELETE_MEMORY_ENTRY = "DELETE FROM memory_entries WHERE id = ?"


class SQLiteProvider(DatabaseProvider):
    """Default (and only MVP) database provider: SQLite over ``sqlite3``."""

    def __init__(self, settings: Settings) -> None:
        """Store the database path; nothing is opened until the first use."""
        self._path = Path(settings.database.path)
        self._connection: sqlite3.Connection | None = None
        self._lock = asyncio.Lock()

    async def init_schema(self) -> None:
        """Open the database and apply pending migrations (idempotent)."""
        logger.info("initialising the database at %s", self._path)
        async with self._lock:
            await asyncio.to_thread(self._connect)

    async def aclose(self) -> None:
        """Close the connection; safe to call more than once."""
        async with self._lock:
            connection, self._connection = self._connection, None
        if connection is not None:
            await asyncio.to_thread(connection.close)
            logger.debug("closed the database at %s", self._path)

    async def get_persona(self, persona_id: str) -> Persona | None:
        row = await self._run(
            lambda connection: connection.execute(
                _SQL_SELECT_PERSONA, (persona_id,)
            ).fetchone(),
            op="get_persona",
        )
        return None if row is None else _persona(row)

    async def list_personas(self) -> list[Persona]:
        rows = await self._run(
            lambda connection: connection.execute(_SQL_SELECT_PERSONAS).fetchall(),
            op="list_personas",
        )
        return [_persona(row) for row in rows]

    async def upsert_persona(self, persona: Persona) -> Persona:
        params = (
            persona.id,
            persona.name,
            persona.description,
            persona.personality,
            persona.system_prompt,
            persona.default_expression,
            json.dumps(persona.expressions),
        )
        await self._run(
            lambda connection: connection.execute(_SQL_UPSERT_PERSONA, params),
            op="upsert_persona",
        )
        return persona

    async def delete_persona(self, persona_id: str) -> None:
        await self._run(
            lambda connection: connection.execute(_SQL_DELETE_PERSONA, (persona_id,)),
            op="delete_persona",
        )

    async def create_chat(self, persona_id: str) -> Chat:
        chat = Chat(id=uuid4().hex, persona_id=persona_id)
        params = (chat.id, chat.persona_id, _iso(chat.created_at))
        await self._run(
            lambda connection: connection.execute(_SQL_INSERT_CHAT, params),
            op="create_chat",
        )
        return chat

    async def get_chat(self, chat_id: str) -> Chat | None:
        row = await self._run(
            lambda connection: connection.execute(
                _SQL_SELECT_CHAT, (chat_id,)
            ).fetchone(),
            op="get_chat",
        )
        return None if row is None else _chat(row)

    async def list_chats(self) -> list[Chat]:
        rows = await self._run(
            lambda connection: connection.execute(_SQL_SELECT_CHATS).fetchall(),
            op="list_chats",
        )
        return [_chat(row) for row in rows]

    async def delete_chat(self, chat_id: str) -> None:
        await self._run(
            lambda connection: connection.execute(_SQL_DELETE_CHAT, (chat_id,)),
            op="delete_chat",
        )

    async def add_message(self, chat_id: str, message: Message) -> StoredMessage:
        stored = StoredMessage(id=uuid4().hex, chat_id=chat_id, message=message)
        params = (
            stored.id,
            chat_id,
            chat_id,
            message.role.value,
            message.content,
            json.dumps([call.model_dump() for call in message.tool_calls]),
            message.tool_call_id,
            _iso(stored.created_at),
        )
        await self._run(
            lambda connection: connection.execute(_SQL_INSERT_MESSAGE, params),
            op="add_message",
        )
        return stored

    async def get_messages(self, chat_id: str, limit: int = 50) -> list[StoredMessage]:
        """Return the last ``limit`` messages in chronological order."""
        rows = await self._run(
            lambda connection: connection.execute(
                _SQL_SELECT_MESSAGES, (chat_id, max(0, limit))
            ).fetchall(),
            op="get_messages",
        )
        return [_stored_message(row) for row in reversed(rows)]

    async def upsert_memory_entry(self, entry: MemoryEntry) -> MemoryEntry:
        params = (entry.id, entry.persona_id, entry.text, _iso(entry.created_at))
        await self._run(
            lambda connection: connection.execute(_SQL_UPSERT_MEMORY_ENTRY, params),
            op="upsert_memory_entry",
        )
        return entry

    async def list_memory_entries(
        self, persona_id: str | None = None
    ) -> list[MemoryEntry]:
        """List facts; ``persona_id=None`` means every persona."""
        if persona_id is None:
            rows = await self._run(
                lambda connection: connection.execute(
                    _SQL_SELECT_MEMORY_ENTRIES
                ).fetchall(),
                op="list_memory_entries",
            )
        else:
            rows = await self._run(
                lambda connection: connection.execute(
                    _SQL_SELECT_MEMORY_ENTRIES_BY_PERSONA, (persona_id,)
                ).fetchall(),
                op="list_memory_entries",
            )
        return [_memory_entry(row) for row in rows]

    async def delete_memory_entry(self, memory_id: str) -> None:
        await self._run(
            lambda connection: connection.execute(
                _SQL_DELETE_MEMORY_ENTRY, (memory_id,)
            ),
            op="delete_memory_entry",
        )

    async def _run(self, operation: Callable[[sqlite3.Connection], T], *, op: str) -> T:
        """Run one synchronous operation in a worker thread, serialised.

        ``sqlite3`` failures are translated here, so no driver exception
        escapes the persistence boundary (EC-07). The operation name (never the
        SQL or its parameters) and the duration go to the ``database`` log;
        failures keep their traceback.
        """
        started = perf_counter()
        async with self._lock:
            connection = await asyncio.to_thread(self._connect)
            try:
                result = await asyncio.to_thread(operation, connection)
            except sqlite3.Error as exc:
                logger.exception("database op=%s failed", op)
                raise StorageError(f"SQLite operation failed: {exc}") from exc
        logger.debug(
            "database op=%s duration_ms=%.2f",
            op,
            (perf_counter() - started) * 1000,
        )
        return result

    def _connect(self) -> sqlite3.Connection:
        """Open and prepare the connection once (runs in a worker thread)."""
        if self._connection is not None:
            return self._connection
        if str(self._path) != ":memory:":
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise StorageError(
                    f"Cannot create the database directory {self._path.parent}: {exc}"
                ) from exc
        try:
            connection = sqlite3.connect(
                self._path, check_same_thread=False, isolation_level=None
            )
        except (sqlite3.Error, OSError) as exc:
            raise StorageError(
                f"Cannot open the SQLite database at {self._path}: {exc}"
            ) from exc
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            if str(self._path) != ":memory:":
                connection.execute("PRAGMA journal_mode = WAL")
            self._migrate(connection)
        except sqlite3.Error as exc:
            connection.close()
            raise StorageError(
                f"Cannot prepare the SQLite database at {self._path}: {exc}"
            ) from exc
        except StorageError:
            connection.close()
            raise
        self._connection = connection
        logger.info("opened the SQLite database at %s", self._path)
        return connection

    @staticmethod
    def _migrate(connection: sqlite3.Connection) -> None:
        """Apply pending migrations, refusing storage from a newer build."""
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if version > _SCHEMA_VERSION:
            raise StorageError(
                f"The database schema version {version} is newer than this build "
                f"supports ({_SCHEMA_VERSION}); refusing to modify it (EC-07)."
            )
        if version < _SCHEMA_VERSION:
            logger.info(
                "applying database migrations v%d -> v%d", version, _SCHEMA_VERSION
            )
        for index in range(version, _SCHEMA_VERSION):
            connection.executescript(_MIGRATIONS[index])
            # PRAGMA statements do not accept bound parameters; the value is a
            # loop counter, never external input.
            connection.execute(f"PRAGMA user_version = {index + 1}")


def _persona(row: sqlite3.Row) -> Persona:
    return Persona(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        personality=row["personality"],
        system_prompt=row["system_prompt"],
        default_expression=row["default_expression"],
        expressions=_expressions(row["expressions"]),
    )


def _chat(row: sqlite3.Row) -> Chat:
    return Chat(
        id=row["id"],
        persona_id=row["persona_id"],
        created_at=_timestamp(row["created_at"]),
    )


def _stored_message(row: sqlite3.Row) -> StoredMessage:
    return StoredMessage(
        id=row["id"],
        chat_id=row["chat_id"],
        message=Message(
            role=_role(row["role"]),
            content=row["content"],
            tool_calls=_tool_calls(row["tool_calls"]),
            tool_call_id=row["tool_call_id"],
        ),
        created_at=_timestamp(row["created_at"]),
    )


def _memory_entry(row: sqlite3.Row) -> MemoryEntry:
    return MemoryEntry(
        id=row["id"],
        persona_id=row["persona_id"],
        text=row["text"],
        created_at=_timestamp(row["created_at"]),
    )


def _expressions(raw: Any) -> dict[str, str]:
    value = _json(raw, "persona expressions")
    if not isinstance(value, dict):
        raise StorageError("Stored persona expressions are not a JSON object (EC-07).")
    return {str(key): str(item) for key, item in value.items()}


def _tool_calls(raw: Any) -> list[ToolCall]:
    if not raw:
        return []
    value = _json(raw, "message tool calls")
    if not isinstance(value, list):
        raise StorageError("Stored tool calls are not a JSON list (EC-07).")
    try:
        return [ToolCall.model_validate(item) for item in value]
    except ValidationError as exc:
        raise StorageError(f"Stored tool calls are corrupted (EC-07): {exc}") from exc


def _role(raw: Any) -> Role:
    try:
        return Role(raw)
    except ValueError as exc:
        raise StorageError(
            f"Stored message role {raw!r} is not supported (EC-07)."
        ) from exc


def _json(raw: Any, what: str) -> Any:
    try:
        return json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise StorageError(f"Stored {what} are corrupted (EC-07).") from exc


def _timestamp(raw: Any) -> datetime:
    """Parse a stored timestamp; a naive value is treated as UTC."""
    try:
        value = datetime.fromisoformat(raw)
    except (TypeError, ValueError) as exc:
        raise StorageError(
            f"Stored timestamp {raw!r} is not ISO 8601 (EC-07)."
        ) from exc
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _iso(value: datetime) -> str:
    """Store UTC ISO 8601 so lexical order equals chronological order."""
    return value.astimezone(UTC).isoformat()
