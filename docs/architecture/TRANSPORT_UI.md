# Transport and UI

Accepted: FastAPI is a thin transport adapter, not the application core. Qt/QML is the reference desktop client. Non-streaming responses are sufficient for MVP; streaming is deferred polish.

FastAPI startup initializes settings and application components once, and shutdown releases resources. Routes validate/translate transport DTOs and call the facade or relevant application controllers. Do not place orchestration, retrieval or provider selection in routes. The core remains callable from Python and tests.

MVP UI: chat and history, persona creation/selection and expression image display, basic memory inspection/deletion, visible tool results/errors. Memory editing is desirable. Advanced configuration can remain file-based; ordinary users should be able to use configured defaults without writing plugins. Exact IPC (Unix socket versus loopback HTTP), endpoint schema and QML integration are open. Keep local transport private by default; do not expose unauthenticated service to the network.

Verify a complete chat flow and Markdown creation through UI/API, and verify the same core behavior without FastAPI.
