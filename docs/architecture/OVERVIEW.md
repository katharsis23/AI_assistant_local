# Architecture overview

Status: agreed architectural direction; each document marks implemented versus proposed details. Accepted decisions override proposals; see the [decision log](DECISIONS.md).

The product is a complete, extensible, Linux-first personalized AI assistant, not a general-purpose framework. Use a modular monolith for the Python backend; the QML client may run separately. Prefer the existing RAG project's Config → Core → Protocol → Provider approach, with pragmatic coupling and minimal abstractions.

```mermaid
flowchart TD
    UI[Qt/QML client] --> API[FastAPI adapter over a Unix domain socket]
    API --> A[Assistant facade / pipeline]
    Script[Python caller / tests] --> A
    C[Global startup settings] --> A
    C --> F[Factories]
    A --> F
    F --> P[Concrete providers]
    A --> K[Typed contracts]
    P --> K
    A --> R[RAG retrieval adapter]
    A --> T[Tool execution]
    A --> B[Context construction]
```

This diagram mixes runtime calls and component creation; it is not an import-dependency graph. Core orchestration uses contracts for replaceable providers; factories are the intentional place that knows concrete implementations. Configuration is a shared dependency, not a transport concern.

## MVP
- Local Ollama and one remote LLM adapter (DeepSeek, OpenAI-compatible).
- SQLite persistence, personas with expression images, chat history, RAG retrieval and memory management.
- One assistant pipeline, optional tool calling, Markdown writing and a minimal Qt/QML client via the FastAPI adapter, which uvicorn serves on a Unix domain socket (ADR-023).
- Model/prompt evaluation and Linux/NixOS verification.

## Non-goals
Streaming, Faster Whisper, centralized permissions, sandboxing, hot reload, distributed execution, independent package per provider, Windows/macOS testing, complex autonomous agents and separate persona roles. The existing RAG project is reused as a separate retrieval-only library, installed as a pinned dependency (ADR-025).

See [index](../ARCHITECTURE.md) for task-specific details.
