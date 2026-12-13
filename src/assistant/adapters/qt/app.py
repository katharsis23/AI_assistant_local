"""Qt application entry point: window, QML engine and process lifecycle.

Start the API first (``python -m assistant.adapters.fastapi``), then launch the
client with ``python -m assistant.adapters.qt.app``. The client only talks to the
server and never starts or stops it (``docs/architecture/QT_CLIENT.md`` §2, §18).

The QML tree lives in ``assistant-ui/qml`` (a standalone, preview-able
prototype); point ``ASSISTANT_QML_DIR`` at it to run from a packaged install.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import os
import sys
import time
from pathlib import Path

import qasync
from PySide6.QtCore import QCoreApplication, QEventLoop
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

from assistant.adapters.fastapi.server import resolve_socket_path
from assistant.adapters.qt.bridge import QmlBridge
from assistant.adapters.qt.client import AssistantClient
from assistant.config.settings import load_settings

logger = logging.getLogger(__name__)

_APP_ROOT = Path(__file__).resolve().parents[4]

# How long the quit handler may spend letting the client close before the
# process gives up on it (the descriptors die with the process anyway).
_CLOSE_TIMEOUT_SECONDS = 2.0


def qml_directory() -> Path:
    """Directory holding ``AppShell.qml`` (override with ``ASSISTANT_QML_DIR``)."""
    override = os.getenv("ASSISTANT_QML_DIR")
    if override:
        return Path(override).expanduser()
    return _APP_ROOT / "assistant-ui" / "qml"


def run(argv: list[str] | None = None) -> int:
    """Create the application, show the side panel, and run until it closes."""
    arguments = list(sys.argv if argv is None else argv)
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    QCoreApplication.setOrganizationName("Assistant")
    QCoreApplication.setApplicationName("Assistant")

    app = QGuiApplication(arguments)
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    settings = load_settings()
    client = AssistantClient(socket_path=resolve_socket_path(settings.transport))
    bridge = QmlBridge(client)

    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("backend", bridge)
    qml_dir = qml_directory()
    engine.addImportPath(str(qml_dir))
    engine.load(str(qml_dir / "AppShell.qml"))
    if not engine.rootObjects():
        loop.close()
        asyncio.set_event_loop(None)
        return 1

    app.aboutToQuit.connect(functools.partial(_close_client, app, client))
    try:
        with loop:
            loop.run_forever()
    finally:
        asyncio.set_event_loop(None)
    return 0


def _close_client(app: QGuiApplication, client: AssistantClient) -> None:
    """Release the HTTP client on the way out, before Qt's loop stops for good.

    ``aboutToQuit`` is emitted while ``QApplication.exec()`` is still on the
    stack, so qasync rejects a nested ``run_until_complete``. Pumping events
    instead delivers the timer callbacks that drive the loop's tasks, which is
    enough for the close to finish. ``run_until_complete`` on the same await
    would raise ``RuntimeError: Event loop stopped before Future completed``
    once ``exec()`` returns, hence the explicit pump.
    """
    task = asyncio.ensure_future(client.aclose())
    deadline = time.monotonic() + _CLOSE_TIMEOUT_SECONDS
    while not task.done() and time.monotonic() < deadline:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
    if not task.done():
        logger.warning("Assistant client close timed out; abandoning it.")
        task.cancel()


def main() -> None:
    """Console entry point: exit with the application's return code."""
    raise SystemExit(run())


if __name__ == "__main__":
    main()
