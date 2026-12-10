"""Qt/QML bridge placeholder (the only module allowed to import Qt).

Qt/PySide6 is not installed yet (see ``shell.nix`` and ``DEV_RULES.md``), so
this is a pure-Python placeholder that keeps the package importable. The real
``QObject`` with slots and signals arrives with the Qt slice
(``CLASS_DIAGRAM.md`` §12 step 6).
"""

from __future__ import annotations

from assistant.api import Assistant

_PENDING = "QmlBridge.{} is pending (CLASS_DIAGRAM §12 step 6)."


class QmlBridge:
    """Placeholder for the Qt adapter; the real one owns an asyncio loop."""

    def __init__(self, assistant: Assistant) -> None:
        self._assistant = assistant

    def sendMessage(self, chat_id: str, text: str) -> None:  # noqa: N802
        raise NotImplementedError(_PENDING.format("sendMessage"))

    def loadChats(self) -> None:  # noqa: N802
        raise NotImplementedError(_PENDING.format("loadChats"))

    def loadPersonas(self) -> None:  # noqa: N802
        raise NotImplementedError(_PENDING.format("loadPersonas"))

    def deleteMemory(self, memory_id: str) -> None:  # noqa: N802
        raise NotImplementedError(_PENDING.format("deleteMemory"))
