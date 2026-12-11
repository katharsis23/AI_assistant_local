"""Unix-socket lifecycle of the transport runner (ADR-023, EC-10).

``ApiServer`` is used without ``run()`` here: entering the context manager binds
and locks down the socket, leaving it removes the file. Only the observable
filesystem behaviour is asserted — no server is started, so these tests stay
fast and never touch the network.
"""

from __future__ import annotations

import os
import signal
import socket
import stat
from pathlib import Path

import pytest

from assistant.adapters.fastapi.server import (
    ApiServer,
    _graceful_signals,
    default_socket_path,
    is_loopback,
    resolve_socket_path,
)
from assistant.config.settings import Settings, TransportSettings, load_settings
from assistant.errors import ConfigError, TransportError


def _settings(socket_path: Path, **transport: object) -> Settings:
    return load_settings(transport={"socket_path": socket_path, **transport})


def _mode(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


def test_the_socket_is_bound_with_restrictive_permissions(tmp_path: Path) -> None:
    path = tmp_path / "run" / "api.sock"

    with ApiServer(_settings(path)) as server:
        assert server.socket_path == path
        info = os.lstat(path)
        assert stat.S_ISSOCK(info.st_mode)
        assert _mode(path) == 0o600

    assert not path.exists()


def test_the_configured_mode_is_applied(tmp_path: Path) -> None:
    path = tmp_path / "api.sock"

    with ApiServer(_settings(path, socket_mode="0640")):
        assert _mode(path) == 0o640


def test_a_stale_socket_is_replaced(tmp_path: Path) -> None:
    path = tmp_path / "api.sock"
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(str(path))
    stale.close()
    assert path.exists()

    with ApiServer(_settings(path)) as server:
        assert server.socket_path == path
        assert path.exists()


def test_a_live_socket_is_not_stolen(tmp_path: Path) -> None:
    path = tmp_path / "api.sock"
    live = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    live.bind(str(path))
    live.listen(1)
    try:
        with pytest.raises(TransportError, match="already listening"):
            ApiServer(_settings(path)).__enter__()
    finally:
        live.close()

    assert path.exists()


def test_a_regular_file_in_the_socket_path_is_never_deleted(tmp_path: Path) -> None:
    path = tmp_path / "api.sock"
    path.write_text("not a socket", encoding="utf-8")

    with pytest.raises(TransportError, match="not a socket"):
        ApiServer(_settings(path)).__enter__()

    assert path.read_text(encoding="utf-8") == "not a socket"


def test_an_unusable_socket_directory_is_a_typed_error(tmp_path: Path) -> None:
    blocked = tmp_path / "run"
    blocked.write_text("a file, not a directory", encoding="utf-8")

    with pytest.raises(TransportError, match="not a directory"):
        ApiServer(_settings(blocked / "api.sock")).__enter__()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_a_permission_failure_is_a_typed_error(tmp_path: Path) -> None:
    locked = tmp_path / "run"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        with pytest.raises(TransportError):
            ApiServer(_settings(locked / "api.sock")).__enter__()
    finally:
        locked.chmod(0o700)


def test_signals_request_a_graceful_shutdown(tmp_path: Path) -> None:
    previous = signal.getsignal(signal.SIGTERM)

    with ApiServer(_settings(tmp_path / "api.sock")) as server:
        with _graceful_signals(server):
            handler = signal.getsignal(signal.SIGTERM)
            assert callable(handler)
            assert server.should_exit is False

            handler(signal.SIGTERM, None)

            assert server.should_exit is True

        # The previous disposition comes back when the scope ends.
        assert signal.getsignal(signal.SIGTERM) == previous


def test_tcp_debug_refuses_a_non_loopback_host() -> None:
    settings = load_settings(transport={"tcp_debug": {"host": "0.0.0.0", "port": 8000}})

    with pytest.raises(ConfigError, match="loopback"):
        ApiServer(settings).__enter__()


def test_tcp_debug_opens_no_socket_file(tmp_path: Path) -> None:
    settings = load_settings(
        transport={"socket_path": tmp_path / "api.sock", "tcp_debug": {"port": 8765}}
    )

    with ApiServer(settings) as server:
        assert server.socket_path is None

    assert not (tmp_path / "api.sock").exists()


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("127.0.0.1", True),
        ("::1", True),
        ("localhost", True),
        ("0.0.0.0", False),
        ("example.com", False),
    ],
)
def test_is_loopback(host: str, expected: bool) -> None:
    assert is_loopback(host) is expected


def test_default_socket_path_lives_in_the_runtime_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))

    assert default_socket_path() == tmp_path / "assistant" / "api.sock"


def test_default_socket_path_falls_back_to_a_per_user_directory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)

    assert f"assistant-{os.getuid()}" in str(default_socket_path())


def test_resolve_socket_path_prefers_the_configured_path(tmp_path: Path) -> None:
    configured = tmp_path / "custom.sock"

    assert resolve_socket_path(TransportSettings(socket_path=configured)) == configured


def test_resolve_socket_path_uses_the_default_when_unset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))

    assert (
        resolve_socket_path(TransportSettings()) == tmp_path / "assistant" / "api.sock"
    )
