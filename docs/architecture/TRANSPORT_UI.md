# Transport and UI

Accepted: FastAPI is a thin transport adapter, not the application core. Qt/QML is the reference desktop client. Non-streaming responses are sufficient for MVP; streaming is deferred polish.

FastAPI startup initializes settings and application components once, and shutdown releases resources. Routes validate/translate transport DTOs and call the facade or relevant application controllers. Do not place orchestration, retrieval or provider selection in routes. The core remains callable from Python and tests.

**FastAPI stays** (ADR-018 and ADR-023): removing it is not planned for this repository. What changes is how the process is reachable — uvicorn is intended to serve the ASGI app on a **Unix domain socket by default**, because a single local client needs no TCP port and nothing should be exposed to the network. Loopback TCP remains only as an explicit fallback for debugging. That makes socket lifecycle part of startup/shutdown (path from configuration, restrictive permissions, stale-socket cleanup, removal on exit) and must report permission problems cleanly (EC-10).

The Qt client talks to the transport through a **strictly typed bridge**: request and response payloads are the validated Pydantic DTOs shared with the HTTP layer, never ad-hoc dicts. A contract change then fails type checking and tests instead of drifting silently between the QML side and the backend.

MVP UI: chat and history, persona creation/selection and expression image display, basic memory inspection/deletion, visible tool results/errors. Memory editing is desirable. Advanced configuration can remain file-based; ordinary users should be able to use configured defaults without writing plugins. IPC is decided (Unix domain socket, ADR-023); the endpoint schema and QML integration details remain open.

Verify a complete chat flow and Markdown creation through UI/API, and verify the same core behavior without FastAPI.
