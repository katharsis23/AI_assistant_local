"""Serving the adapter over a Unix domain socket (ADR-023).

The socket is the default endpoint: no TCP port is opened and nothing is
reachable from the network. uvicorn can bind a UDS itself, but then it owns the
file: it keeps whatever mode the path already had and defaults to ``0o666``.
That is too permissive for a local API, so this module binds the socket with
:func:`socket.socket` first, hands it to uvicorn pre-bound and manages the file
itself — restrictive permissions, stale-socket cleanup, removal on exit.

Every filesystem problem becomes a typed
:class:`~assistant.errors.TransportError` (``EDGE_CASES.md`` EC-10) instead of
an ``OSError`` traceback. TCP is only available through the explicit
``transport.tcp_debug`` setting and refuses a non-loopback host.

:func:`serve` also owns signal handling: SIGINT/SIGTERM request a shutdown
instead of killing the process, so the socket file is removed on the way out.
"""

from __future__ import annotations

import ipaddress
import os
import signal
import socket
import stat
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import TracebackType

import uvicorn
from fastapi import FastAPI

from assistant.adapters.fastapi.app import AssistantFactory, create_app
from assistant.config.settings import (
    Settings,
    TcpDebugSettings,
    TransportSettings,
    load_settings,
)
from assistant.errors import ConfigError, TransportError
from assistant.logging import configure_logging, get_logger

logger = get_logger("server")

_RUNTIME_SUBDIR = "assistant"
_SOCKET_NAME = "api.sock"
_PROBE_TIMEOUT_SECONDS = 0.5


def default_socket_path() -> Path:
    """Return ``$XDG_RUNTIME_DIR/assistant/api.sock`` or a per-user fallback.

    The fallback keeps the path out of the shared ``/tmp`` namespace
    (``/tmp/assistant-<uid>/api.sock``) so no other user can squat on it.
    """
    runtime_dir = os.getenv("XDG_RUNTIME_DIR")
    if runtime_dir:
        return Path(runtime_dir) / _RUNTIME_SUBDIR / _SOCKET_NAME
    fallback = f"{_RUNTIME_SUBDIR}-{os.getuid()}"
    return Path(tempfile.gettempdir()) / fallback / _SOCKET_NAME


def resolve_socket_path(transport: TransportSettings) -> Path:
    """Configured socket path, or the XDG default when it is unset."""
    if transport.socket_path is None:
        return default_socket_path()
    return Path(transport.socket_path).expanduser()


def is_loopback(host: str) -> bool:
    """True for ``localhost`` and any loopback IP literal."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class ApiServer:
    """Owns the uvicorn server *and* the endpoint it listens on.

    Used as a context manager so the socket is bound before ``run()`` and the
    file is always removed afterwards, including when startup fails::

        with ApiServer(settings) as server:
            server.run()

    ``run()`` blocks and installs signal handlers when called from the main
    thread; :meth:`shutdown` asks it to stop, which is what tests use.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        assistant_factory: AssistantFactory | None = None,
    ) -> None:
        self._settings = settings or load_settings()
        self._factory = assistant_factory
        self._server: uvicorn.Server | None = None
        self._socket: socket.socket | None = None
        self._socket_path: Path | None = None
        self._socket_identity: tuple[int, int] | None = None

    @property
    def socket_path(self) -> Path | None:
        """The Unix socket in use, or ``None`` when serving TCP."""
        return self._socket_path

    @property
    def should_exit(self) -> bool:
        """True once a shutdown has been requested, ``False`` while serving."""
        return self._server is not None and self._server.should_exit

    def __enter__(self) -> ApiServer:
        app = create_app(self._settings, assistant_factory=self._factory)
        tcp = self._settings.transport.tcp_debug
        if tcp is not None:
            self._server = _tcp_server(app, tcp)
            logger.info(
                "Serving the assistant API on %s:%s (transport.tcp_debug).",
                tcp.host,
                tcp.port,
            )
            return self

        transport = self._settings.transport
        path = resolve_socket_path(transport)
        sock, identity = _bind_socket(path, transport.socket_mode)
        self._socket = sock
        self._socket_path = path
        self._socket_identity = identity
        # The request middleware logs one structured line per exchange; uvicorn's
        # access log would only duplicate it without the timing and request id.
        self._server = uvicorn.Server(
            uvicorn.Config(app, log_level="info", access_log=False)
        )
        logger.info(
            "Serving the assistant API on the Unix socket %s (mode %04o).",
            path,
            transport.socket_mode,
        )
        return self

    def run(self) -> None:
        """Serve until :meth:`shutdown` or a termination signal."""
        server = self._require_server()
        if self._socket is not None:
            server.run(sockets=[self._socket])
        else:
            server.run()

    def shutdown(self) -> None:
        """Ask a running server to stop; safe to call before or after ``run()``."""
        if self._server is not None:
            self._server.should_exit = True

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._server = None
        # uvicorn closes the socket during a graceful shutdown; closing an
        # already closed socket object is a no-op.
        if self._socket is not None:
            self._socket.close()
            self._socket = None
        if self._socket_path is not None and self._socket_identity is not None:
            _remove_socket(self._socket_path, self._socket_identity)
        self._socket_path = None
        self._socket_identity = None

    def _require_server(self) -> uvicorn.Server:
        if self._server is None:
            raise ConfigError(
                "The server is not configured; use it as a context manager."
            )
        return self._server


def serve(
    settings: Settings | None = None,
    *,
    assistant_factory: AssistantFactory | None = None,
) -> None:
    """Run the adapter: Unix socket by default, loopback TCP only on request."""
    configure_logging()
    logger.info("assistant API runner starting")
    with ApiServer(settings, assistant_factory=assistant_factory) as server:
        with _graceful_signals(server):
            server.run()
    logger.info("assistant API runner stopped")


@contextmanager
def _graceful_signals(server: ApiServer) -> Iterator[None]:
    """Turn SIGINT/SIGTERM into a shutdown request instead of a hard exit.

    uvicorn restores the handlers it replaced and then re-raises the captured
    signal, so with the default disposition the process dies *before* the
    ``ApiServer`` context manager can remove the socket file. Installing our own
    handler first makes that re-raise a no-op: it requests the same shutdown
    again and returns, so ``serve`` unwinds and cleanup runs. A hard ``SIGKILL``
    still leaves the file behind — the stale-socket cleanup on the next start
    covers that case.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def request_shutdown(signum: int, frame: object) -> None:
        logger.info("Received %s; shutting down.", signal.Signals(signum).name)
        server.shutdown()

    handled = (signal.SIGINT, signal.SIGTERM)
    previous = {sig: signal.signal(sig, request_shutdown) for sig in handled}
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _tcp_server(app: FastAPI, tcp: TcpDebugSettings) -> uvicorn.Server:
    """Build the debug TCP server; anything but loopback is refused."""
    if not is_loopback(tcp.host):
        raise ConfigError(
            f"transport.tcp_debug.host {tcp.host!r} is not a loopback address; "
            "the local API must not be exposed to the network (ADR-023)."
        )
    logger.warning(
        "transport.tcp_debug is enabled: serving on http://%s:%d for debugging.",
        tcp.host,
        tcp.port,
    )
    return uvicorn.Server(
        uvicorn.Config(
            app, host=tcp.host, port=tcp.port, log_level="info", access_log=False
        )
    )


def _bind_socket(path: Path, mode: int) -> tuple[socket.socket, tuple[int, int]]:
    """Bind ``path`` with ``mode`` and return the socket plus its identity."""
    _prepare_directory(path)
    _remove_stale_socket(path)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        identity = _bind_and_lock_down(sock, path, mode)
    except BaseException:
        sock.close()
        raise
    return sock, identity


def _prepare_directory(path: Path) -> None:
    """Create the parent directory (``0o700``) or validate the existing one."""
    directory = path.parent
    try:
        if directory.is_dir():
            return
        if directory.exists():
            raise TransportError(
                f"The socket directory {directory} is not a directory (EC-10)."
            )
        directory.mkdir(parents=True, mode=0o700)
    except OSError as exc:
        raise TransportError(
            f"Cannot prepare the socket directory {directory}: {exc} (EC-10)."
        ) from exc


def _remove_stale_socket(path: Path) -> None:
    """Drop a leftover socket; refuse to touch a live server or a real file."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise TransportError(
            f"Cannot inspect the socket path {path}: {exc} (EC-10)."
        ) from exc

    if not stat.S_ISSOCK(info.st_mode):
        raise TransportError(
            f"{path} exists and is not a socket; refusing to delete it (EC-10)."
        )
    if _is_serving(path):
        raise TransportError(
            f"Another server is already listening on {path}; stop it first (EC-10)."
        )
    try:
        path.unlink()
        logger.info("Removed the stale socket %s.", path)
    except OSError as exc:
        raise TransportError(
            f"Cannot remove the stale socket {path}: {exc} (EC-10)."
        ) from exc


def _is_serving(path: Path) -> bool:
    """True when something still accepts connections on ``path``."""
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(_PROBE_TIMEOUT_SECONDS)
    try:
        probe.connect(str(path))
    except (ConnectionRefusedError, FileNotFoundError):
        return False
    except OSError as exc:
        raise TransportError(f"Cannot probe the socket {path}: {exc} (EC-10).") from exc
    finally:
        probe.close()
    return True


def _bind_and_lock_down(sock: socket.socket, path: Path, mode: int) -> tuple[int, int]:
    """Bind under a closed umask, enforce ``mode`` and verify it took effect."""
    previous_umask = os.umask(0o777)
    try:
        sock.bind(str(path))
    except OSError as exc:
        raise TransportError(
            f"Cannot bind the Unix socket {path}: {exc} (EC-10)."
        ) from exc
    finally:
        os.umask(previous_umask)

    try:
        os.chmod(path, mode)
        info = os.stat(path)
    except OSError as exc:
        raise TransportError(
            f"Cannot restrict the socket {path} to mode {mode:04o}: {exc} (EC-10)."
        ) from exc

    actual = stat.S_IMODE(info.st_mode)
    if actual != mode:
        raise TransportError(
            f"The socket {path} has mode {actual:04o} instead of {mode:04o} (EC-10)."
        )
    return info.st_dev, info.st_ino


def _remove_socket(path: Path, identity: tuple[int, int]) -> None:
    """Remove the socket file, but only while it is still the one we created."""
    try:
        info = os.lstat(path)
    except OSError:
        return
    if (info.st_dev, info.st_ino) != identity:
        logger.warning("Leaving %s in place: it was replaced by another process.", path)
        return
    try:
        path.unlink()
    except OSError as exc:
        logger.warning("Cannot remove the socket %s: %s", path, exc)
