"""Qt/QML adapter: typed client, QML bridge and the application entry point.

``client`` owns the wire protocol and imports no Qt, so it stays importable (and
testable) on a server-only install. ``bridge`` and ``app`` are the Qt boundary
described in ``docs/architecture/QT_CLIENT.md``.
"""
