"""``python -m assistant.adapters.fastapi``: serve the API on its Unix socket.

The runner is intentionally tiny: it delegates to
:func:`assistant.adapters.fastapi.server.serve`, which binds
``$XDG_RUNTIME_DIR/assistant/api.sock`` (or ``transport.socket_path``),
restricts it to ``transport.socket_mode`` and removes it on exit (ADR-023).
"""

from __future__ import annotations

from assistant.adapters.fastapi.server import serve

if __name__ == "__main__":
    serve()
