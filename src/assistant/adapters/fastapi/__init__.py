"""FastAPI transport adapter (ADR-018, ADR-023).

``create_app`` builds the ASGI app; ``serve`` runs it over a Unix domain socket
by default. ``python -m assistant.adapters.fastapi`` is the supported entry
point (see ``__main__.py``).
"""

from assistant.adapters.fastapi.app import AssistantFactory, create_app
from assistant.adapters.fastapi.server import (
    ApiServer,
    default_socket_path,
    is_loopback,
    resolve_socket_path,
    serve,
)

__all__ = [
    "ApiServer",
    "AssistantFactory",
    "create_app",
    "default_socket_path",
    "is_loopback",
    "resolve_socket_path",
    "serve",
]
