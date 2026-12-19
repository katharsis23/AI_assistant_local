#!/usr/bin/env python3
"""Reproducible A1 baseline benchmark (``DEVELOPMENT_SPEC.md`` A1, v0.1.1).

Captures the evidence the baseline protocol asks for before any behaviour
change: pinned git SHA, sanitized configuration, model/embedding versions,
environment specs, the full ``pytest`` output, and latency/memory measurements
for context building, retrieval, indexing and generation with p50/p95 and
embedding call counts.

Two modes:

* ``offline`` - in-process fakes (``tests/fakes.py``). Fast, deterministic and
  independent of any running service; it measures the orchestration overhead
  (token estimate, budget, persistence of one turn) without a model.
* ``live`` - local Ollama (configured generation model plus its embedding
  model) and the real ``documentation-helper`` retriever over a temporary
  vector store. A missing service is recorded as an explicit error/skip with
  the reason instead of failing the whole run.

Only synthetic text generated below is sent or measured, and the report keeps
counts and timings only: no user text, prompt or secret is written.

Usage (from the repository root, inside the Nix shell)::

    nix-shell --run "poetry run python scripts/benchmark_baseline.py"

    nix-shell --run "poetry run python scripts/benchmark_baseline.py \
        --mode offline --output /tmp/baseline-a1.json --no-pytest"
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import platform
import resource
import subprocess
import sys
import tempfile
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from time import perf_counter
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(REPO_ROOT), str(REPO_ROOT / "src")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from tests.fakes import (  # noqa: E402
    FakeLLMProvider,
    InMemoryDatabase,
    InMemoryRetriever,
)

from assistant.config.settings import Settings, load_settings  # noqa: E402
from assistant.core.assistant import Assistant  # noqa: E402
from assistant.core.context import (  # noqa: E402
    ContextBuilder,
    DialogueMemorySource,
    FactsSource,
    HistorySource,
    PersonaSource,
    TokenEstimator,
)
from assistant.llm.ollama import OllamaProvider  # noqa: E402
from assistant.logging import (  # noqa: E402
    LOG_LEVEL_ENV,
    configure_logging,
    get_logger,
)
from assistant.memory.protocol import Retriever  # noqa: E402
from assistant.memory.rag_adapter import RagRetriever  # noqa: E402
from assistant.memory.service import MemoryService  # noqa: E402
from assistant.models import (  # noqa: E402
    Chat,
    ChatRequest,
    ChatState,
    Message,
    Persona,
    RetrievedChunk,
    Role,
    StoredMessage,
)

PROTOCOL_ID = "a1-baseline-v1"
CORPUS_ID = "a1-synthetic-v1"
QUERY_SET_ID = "a1-synthetic-queries-v1"
PERSONA_ID = "bench-persona"
CHAT_ID = "bench-chat"

FACT_COUNT = 10
GLOBAL_FACT_COUNT = 10
TURN_COUNT = 20
HISTORY_TURNS = 10
DEFAULT_REPEATS = 200
DEFAULT_LIVE_REPEATS = 5
DEFAULT_GENERATION_REPEATS = 3

_TOPICS = (
    "architecture",
    "gardening",
    "cooking",
    "cycling",
    "astronomy",
    "notebooks",
    "railways",
    "painting",
    "budgeting",
    "hiking",
    "languages",
    "repairs",
)
_PEOPLE = ("alex", "blair", "casey", "dana", "ellis", "finley")


# ---------------------------------------------------------------------------
# Fixed synthetic corpus and query set (no private text)
# ---------------------------------------------------------------------------


def _fact_text(index: int) -> str:
    topic = _TOPICS[index % len(_TOPICS)]
    person = _PEOPLE[index % len(_PEOPLE)]
    return f"Synthetic fact {index}: {person} keeps notes about {topic}."


def _turn_text(index: int) -> tuple[str, str]:
    topic = _TOPICS[index % len(_TOPICS)]
    return (
        f"synthetic question {index} about {topic}",
        f"synthetic answer {index} describing {topic} in two sentences",
    )


def _queries() -> list[str]:
    return [f"what does the user prefer about {topic}?" for topic in _TOPICS]


def _bench_persona() -> Persona:
    return Persona(
        id=PERSONA_ID,
        name="Bench Persona",
        description="Synthetic persona used by the baseline script.",
        personality="Calm and precise.",
        system_prompt="You are a helpful personal assistant. Answer concisely.",
        default_expression="neutral",
        expressions={},
    )


async def _seed_memory(
    memory: MemoryService, *, chat_id: str = CHAT_ID
) -> list[StoredMessage]:
    """Index the fixed corpus through the real memory paths.

    Returns the stored messages of the last :data:`HISTORY_TURNS` turns so the
    context builder can be given those turns as history.
    """
    for index in range(FACT_COUNT):
        await memory.remember_fact(_fact_text(index), PERSONA_ID)
    for index in range(GLOBAL_FACT_COUNT):
        await memory.remember_fact(f"Global {_fact_text(index)}", None)
    history: list[StoredMessage] = []
    for index in range(TURN_COUNT):
        question, answer = _turn_text(index)
        user = StoredMessage(
            id=f"bench-u{index}",
            chat_id=chat_id,
            message=Message(role=Role.user, content=question),
        )
        assistant = StoredMessage(
            id=f"bench-a{index}",
            chat_id=chat_id,
            message=Message(role=Role.assistant, content=answer),
        )
        await memory.index_turn(chat_id, PERSONA_ID, user, assistant)
        if index >= TURN_COUNT - HISTORY_TURNS:
            history.extend((user, assistant))
    return history


def _state(history: list[StoredMessage]) -> ChatState:
    return ChatState(
        chat=Chat(id=CHAT_ID, persona_id=PERSONA_ID),
        persona=_bench_persona(),
        history=history,
    )


# ---------------------------------------------------------------------------
# Measurement and spy helpers
# ---------------------------------------------------------------------------


def _percentile(ordered: list[float], fraction: float) -> float:
    """Nearest-rank percentile over an already sorted sample."""
    index = max(0, math.ceil(fraction * len(ordered)) - 1)
    return ordered[index]


def _summary(values: list[float]) -> dict[str, Any]:
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "p50_ms": round(_percentile(ordered, 0.50), 3),
        "p95_ms": round(_percentile(ordered, 0.95), 3),
        "min_ms": round(ordered[0], 3),
        "max_ms": round(ordered[-1], 3),
        "mean_ms": round(sum(ordered) / len(ordered), 3),
    }


async def _measure(
    action: Callable[[int], Awaitable[Any]],
    *,
    repeats: int,
    warmup: int = 1,
) -> list[float]:
    """Run ``action`` after ``warmup`` discarded calls and time each repeat."""
    for index in range(warmup):
        await action(index)
    samples: list[float] = []
    for index in range(repeats):
        started = perf_counter()
        await action(index)
        samples.append((perf_counter() - started) * 1000.0)
    return samples


class CountingRetriever(Retriever):
    """Pass-through retriever spy for call counts.

    One ``retrieve`` call maps to one embedding request inside the RAG library
    (the library embeds the query per search); the synthetic documents are
    short enough that one ``index_text`` call is a single chunk as well.
    """

    def __init__(self, inner: Retriever) -> None:
        self._inner = inner
        self.retrieve_calls = 0
        self.index_calls = 0

    def reset(self) -> None:
        self.retrieve_calls = 0
        self.index_calls = 0

    async def retrieve(
        self,
        query: str,
        top_k: int = 5,
        filters: Mapping[str, Any] | None = None,
    ) -> list[RetrievedChunk]:
        self.retrieve_calls += 1
        return await self._inner.retrieve(query, top_k=top_k, filters=filters)

    async def index_text(
        self,
        doc_id: str,
        text: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        self.index_calls += 1
        await self._inner.index_text(doc_id, text, metadata)

    async def delete(self, doc_ids: Sequence[str]) -> None:
        await self._inner.delete(doc_ids)

    async def delete_where(self, filters: Mapping[str, Any]) -> None:
        await self._inner.delete_where(filters)

    async def aclose(self) -> None:
        await self._inner.aclose()


# ---------------------------------------------------------------------------
# Manifest: git, environment, models, config, pytest, memory
# ---------------------------------------------------------------------------


def _run_git_raw(*args: str) -> str:
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=REPO_ROOT,
            capture_output=True,
            check=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return completed.stdout


def _run_git(*args: str) -> str:
    return _run_git_raw(*args).strip()


def _git_manifest() -> dict[str, Any]:
    # ``--porcelain`` lines start with the two status columns and a space; the
    # raw output is kept because ``strip()`` would eat the first line's space
    # and shift its path by one character.
    status = _run_git_raw("status", "--porcelain")
    return {
        "sha": _run_git("rev-parse", "HEAD"),
        "branch": _run_git("rev-parse", "--abbrev-ref", "HEAD"),
        "subject": _run_git("log", "-1", "--pretty=%s"),
        "dirty_paths": [line[3:] for line in status.splitlines() if line.strip()],
    }


def _proc_value(path: str, keyword: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if line.lower().startswith(keyword):
                    if ":" in line:
                        return line.split(":", 1)[1].strip()
                    return line.strip()
    except OSError:
        return None
    return None


def _memory_total_gib() -> float | None:
    raw = _proc_value("/proc/meminfo", "memtotal")
    if not raw:
        return None
    try:
        return round(int(raw.split()[0]) / 1024 / 1024, 2)
    except (ValueError, IndexError):
        return None


def _distribution_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _environment_manifest() -> dict[str, Any]:
    return {
        "platform": platform.platform(),
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "python_executable": sys.executable,
        "logical_cpus": os.cpu_count(),
        "cpu_model": _proc_value("/proc/cpuinfo", "model name"),
        "memory_total_gib": _memory_total_gib(),
        "packages": {
            name: _distribution_version(name)
            for name in (
                "ai-framework-assistant",
                "documentation-helper",
                "pydantic",
                "pydantic-settings",
                "httpx",
                "fastapi",
                "pytest",
                "ruff",
                "mypy",
            )
        },
    }


def _memory_manifest() -> dict[str, Any]:
    peak_kib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    rss_raw = _proc_value("/proc/self/status", "vmrss")
    rss_kib: int | None = None
    if rss_raw and rss_raw.split()[0].isdigit():
        rss_kib = int(rss_raw.split()[0])
    return {
        "peak_rss_mib": round(peak_kib / 1024, 2),
        "current_rss_mib": None if rss_kib is None else round(rss_kib / 1024, 2),
        "source": (
            "resource.getrusage(RUSAGE_SELF).ru_maxrss (KiB) and "
            "/proc/self/status VmRSS"
        ),
    }


def _sanitized_config(settings: Settings) -> dict[str, Any]:
    data = settings.model_dump(mode="json")
    llm = data.get("llm")
    if isinstance(llm, dict):
        llm["api_key"] = "<redacted>" if settings.llm.api_key is not None else None
    return data


def _pytest_manifest() -> dict[str, Any]:
    command = [sys.executable, "-m", "pytest", "-q"]
    try:
        completed = subprocess.run(
            command,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=600,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
    output = (completed.stdout + completed.stderr).strip()
    lines = [line for line in output.splitlines() if line.strip()]
    return {
        "command": "python -m pytest -q",
        "returncode": completed.returncode,
        "summary": lines[-1] if lines else "",
        "output": output,
    }


async def _ollama_manifest(url: str) -> dict[str, Any]:
    async with httpx.AsyncClient(base_url=url, timeout=5.0) as client:
        tags = (await client.get("/api/tags")).json()
        version = (await client.get("/api/version")).json()
    models = [
        {
            "name": model.get("name"),
            "digest": model.get("digest"),
            "size": model.get("size"),
            "modified_at": model.get("modified_at"),
        }
        for model in tags.get("models", [])
        if isinstance(model, dict)
    ]
    return {"url": url, "version": version.get("version"), "models": models}


def _ollama_name(name: str) -> str:
    """Normalise an Ollama reference: ``bge-m3`` is ``bge-m3:latest``."""
    return name if ":" in name else f"{name}:latest"


def _installed_models(models: list[dict[str, Any]]) -> set[str]:
    return {_ollama_name(str(model.get("name") or "")) for model in models}


def _select_generation_model(
    configured: str, models: list[dict[str, Any]]
) -> tuple[str, str]:
    """Return the model to benchmark and the reason it was chosen."""
    installed = _installed_models(models)
    if _ollama_name(configured) in installed:
        return configured, "configured llm.model is installed"
    for candidate in ("gemma2:2b", "qwen2.5-coder:7b"):
        if _ollama_name(candidate) in installed:
            return (
                candidate,
                f"fallback: configured model {configured!r} is not installed",
            )
    raise RuntimeError(
        f"neither the configured model {configured!r} nor the fallbacks are installed"
    )


# ---------------------------------------------------------------------------
# Offline benchmarks (in-process fakes)
# ---------------------------------------------------------------------------


def _builder(memory: MemoryService, settings: Settings) -> ContextBuilder:
    return ContextBuilder(
        sources=[
            PersonaSource(),
            FactsSource(memory),
            HistorySource(),
            DialogueMemorySource(memory),
        ],
        estimator=TokenEstimator(),
        budget_tokens=settings.context.context_budget_tokens,
        reserved_output_tokens=settings.context.reserved_output_tokens,
    )


async def _offline_context_build(settings: Settings, repeats: int) -> dict[str, Any]:
    memory = MemoryService(InMemoryRetriever(), settings.rag)
    state = _state(await _seed_memory(memory))
    builder = _builder(memory, settings)
    query = _queries()[0]

    async def action(index: int) -> None:
        await builder.build(state, query, [])

    return _summary(await _measure(action, repeats=repeats))


async def _offline_retrieval(settings: Settings, repeats: int) -> dict[str, Any]:
    memory = MemoryService(InMemoryRetriever(), settings.rag)
    await _seed_memory(memory)
    queries = _queries()

    async def action(index: int) -> None:
        query = queries[index % len(queries)]
        await memory.recall_facts(query, PERSONA_ID)
        await memory.recall_dialogue(query, PERSONA_ID)

    return _summary(await _measure(action, repeats=repeats))


async def _offline_indexing(settings: Settings, repeats: int) -> dict[str, Any]:
    memory = MemoryService(InMemoryRetriever(), settings.rag)

    async def action(index: int) -> None:
        user = StoredMessage(
            id=f"bench-new-u{index}",
            chat_id=CHAT_ID,
            message=Message(role=Role.user, content=f"synthetic new question {index}"),
        )
        assistant = StoredMessage(
            id=f"bench-new-a{index}",
            chat_id=CHAT_ID,
            message=Message(
                role=Role.assistant, content=f"synthetic new answer {index}"
            ),
        )
        await memory.index_turn(CHAT_ID, PERSONA_ID, user, assistant)

    return _summary(await _measure(action, repeats=repeats))


async def _offline_generation(settings: Settings, repeats: int) -> dict[str, Any]:
    """Time one full ``Assistant.chat`` turn, discarding the first as warm-up.

    The turn runs against the seeded corpus through the same retriever the
    memory service uses, so the timed turn includes recall, context build,
    generation, persistence and indexing.
    """
    queries = _queries()
    samples: list[float] = []
    for index in range(repeats + 1):
        retriever = InMemoryRetriever()
        memory = MemoryService(retriever, settings.rag)
        database = InMemoryDatabase()
        await database.upsert_persona(_bench_persona())
        chat = await database.create_chat(PERSONA_ID)
        history = await _seed_memory(memory, chat_id=chat.id)
        for stored in history:
            await database.add_message(chat.id, stored.message)
        assistant = Assistant(
            settings=settings,
            llm=FakeLLMProvider(reply="Noted."),
            database=database,
            retriever=retriever,
        )
        request = ChatRequest(
            chat_id=chat.id, persona_id=PERSONA_ID, text=queries[index % len(queries)]
        )
        started = perf_counter()
        await assistant.chat(request)
        elapsed = (perf_counter() - started) * 1000.0
        await assistant.close()
        if index:
            samples.append(elapsed)
    return _summary(samples)


async def _offline_call_counts(settings: Settings) -> dict[str, int]:
    spy = CountingRetriever(InMemoryRetriever())
    memory = MemoryService(spy, settings.rag)
    database = InMemoryDatabase()
    await database.upsert_persona(_bench_persona())
    chat = await database.create_chat(PERSONA_ID)
    await _seed_memory(memory, chat_id=chat.id)
    assistant = Assistant(
        settings=settings,
        llm=FakeLLMProvider(reply="Noted."),
        database=database,
        retriever=spy,
    )
    spy.reset()
    await assistant.chat(
        ChatRequest(chat_id=chat.id, persona_id=PERSONA_ID, text=_queries()[0])
    )
    counts = {
        "retrieve_calls_per_turn": spy.retrieve_calls,
        "index_text_calls_per_turn": spy.index_calls,
        "estimated_embedding_calls_per_turn": spy.retrieve_calls + spy.index_calls,
    }
    await assistant.close()
    return counts


async def _offline_section(settings: Settings, repeats: int) -> dict[str, Any]:
    return {
        "description": (
            "in-process fakes (tests/fakes.py); measures orchestration overhead, "
            "not model or embedding latency"
        ),
        "context_build": await _offline_context_build(settings, repeats),
        "retrieval": await _offline_retrieval(settings, repeats),
        "indexing": await _offline_indexing(settings, repeats),
        "generation_turn": await _offline_generation(settings, repeats),
        "embedding_call_counts": await _offline_call_counts(settings),
    }


# ---------------------------------------------------------------------------
# Live benchmarks (local Ollama + real RAG retriever on a temporary store)
# ---------------------------------------------------------------------------


async def _live_retrieval_indexing_context(
    settings: Settings,
    memory: MemoryService,
    builder: ContextBuilder,
    state: ChatState,
    queries: list[str],
    repeats: int,
) -> dict[str, Any]:
    cold_started = perf_counter()
    await memory.recall_facts(queries[0], PERSONA_ID)
    await memory.recall_dialogue(queries[0], PERSONA_ID)
    cold_ms = round((perf_counter() - cold_started) * 1000.0, 3)

    async def retrieval_action(index: int) -> None:
        query = queries[index % len(queries)]
        await memory.recall_facts(query, PERSONA_ID)
        await memory.recall_dialogue(query, PERSONA_ID)

    async def indexing_action(index: int) -> None:
        user = StoredMessage(
            id=f"live-u{index}",
            chat_id=CHAT_ID,
            message=Message(role=Role.user, content=f"synthetic live question {index}"),
        )
        assistant = StoredMessage(
            id=f"live-a{index}",
            chat_id=CHAT_ID,
            message=Message(
                role=Role.assistant, content=f"synthetic live answer {index}"
            ),
        )
        await memory.index_turn(CHAT_ID, PERSONA_ID, user, assistant)

    async def context_action(index: int) -> None:
        await builder.build(state, queries[index % len(queries)], [])

    retrieval_warm = await _measure(retrieval_action, repeats=repeats, warmup=0)
    indexing = await _measure(indexing_action, repeats=repeats, warmup=0)
    context_build = await _measure(context_action, repeats=repeats)
    return {
        "retrieval": {
            "cold_ms": cold_ms,
            "warm": _summary(retrieval_warm),
            "note": "one sample = recall_facts + recall_dialogue (three retrieve calls)",
        },
        "indexing": _summary(indexing),
        "context_build": _summary(context_build),
    }


async def _live_generation(
    settings: Settings,
    spy: CountingRetriever,
    queries: list[str],
    repeats: int,
) -> dict[str, Any]:
    database = InMemoryDatabase()
    await database.upsert_persona(_bench_persona())
    assistant = Assistant(
        settings=settings,
        llm=OllamaProvider(settings),
        database=database,
        retriever=spy,
    )
    samples: list[float] = []
    error: str | None = None
    try:
        for index in range(repeats + 1):
            request = ChatRequest(
                persona_id=PERSONA_ID, text=queries[index % len(queries)]
            )
            started = perf_counter()
            try:
                await assistant.chat(request)
            except Exception as exc:  # recorded, never raised from the report
                error = f"{type(exc).__name__}: {exc}"
                break
            elapsed = (perf_counter() - started) * 1000.0
            if index:
                samples.append(elapsed)
        counts: dict[str, int] | None = None
        if samples:
            spy.reset()
            try:
                await assistant.chat(
                    ChatRequest(persona_id=PERSONA_ID, text=queries[0])
                )
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
            else:
                counts = {
                    "retrieve_calls_per_turn": spy.retrieve_calls,
                    "index_text_calls_per_turn": spy.index_calls,
                    "estimated_embedding_calls_per_turn": (
                        spy.retrieve_calls + spy.index_calls
                    ),
                }
    finally:
        await assistant.close()
    return {
        "error": error,
        "warm": None if not samples else _summary(samples),
        "embedding_call_counts": counts,
        "note": (
            "the first call is a discarded warm-up that loads the model in "
            "Ollama; each further call is one complete /chat turn on a fresh "
            "chat, so the retrieved memory index grows by one indexed turn per "
            "sample (at most four turns)"
        ),
    }


def _ollama_url(settings: Settings) -> str:
    """Return the configured Ollama URL exactly as the adapters will use it."""
    raw = settings.llm.provider_config.get("url", "http://localhost:11434")
    return str(raw)


def _live_settings(settings: Settings, *, tmp: Path, model: str) -> Settings:
    """Copy settings with a temporary index and the selected model.

    Ollama URLs are left exactly as configured (``llm.provider_config.url`` and
    ``rag.provider_config.embedding_url``): the script must talk to the same
    endpoint the real adapters use, including a wildcard bind address.
    """
    llm_config = dict(settings.llm.provider_config)
    llm_config["url"] = _ollama_url(settings)
    rag_config = dict(settings.rag.provider_config)
    rag_config["db_path"] = str(tmp / "rag_store.db")
    rag_config["uploads_dir"] = str(tmp / "rag_uploads")
    return settings.model_copy(
        update={
            "llm": settings.llm.model_copy(
                update={"model": model, "provider_config": llm_config}
            ),
            "rag": settings.rag.model_copy(update={"provider_config": rag_config}),
        }
    )


async def _live_call_counts(
    spy: CountingRetriever,
    memory: MemoryService,
    builder: ContextBuilder,
    state: ChatState,
    query: str,
) -> dict[str, dict[str, int]]:
    """Count retriever calls for one recall, context build and indexing."""

    def snapshot() -> dict[str, int]:
        return {
            "retrieve_calls": spy.retrieve_calls,
            "index_text_calls": spy.index_calls,
        }

    spy.reset()
    await memory.recall_facts(query, PERSONA_ID)
    await memory.recall_dialogue(query, PERSONA_ID)
    recall = snapshot()

    spy.reset()
    await builder.build(state, query, [])
    context_build = snapshot()

    spy.reset()
    user = StoredMessage(
        id="probe-u",
        chat_id=CHAT_ID,
        message=Message(role=Role.user, content="synthetic probe question"),
    )
    answer = StoredMessage(
        id="probe-a",
        chat_id=CHAT_ID,
        message=Message(role=Role.assistant, content="synthetic probe answer"),
    )
    await memory.index_turn(CHAT_ID, PERSONA_ID, user, answer)
    indexing = snapshot()
    return {"recall": recall, "context_build": context_build, "index_turn": indexing}


async def _live_section(
    settings: Settings, live_repeats: int, generation_repeats: int
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run the live benchmarks; return ``(ollama_manifest, results)``."""
    url = _ollama_url(settings)
    try:
        manifest = await _ollama_manifest(url)
    except Exception as exc:  # recorded, never raised from the report
        reason = f"{type(exc).__name__}: {exc}"
        return {"url": url, "error": reason, "models": []}, {
            "skipped": f"Ollama at {url} is unreachable ({reason})"
        }

    models = list(manifest.get("models", []))
    manifest["configured_generation_model"] = settings.llm.model
    try:
        model, reason = _select_generation_model(settings.llm.model, models)
    except RuntimeError as exc:
        return manifest, {"skipped": str(exc)}
    manifest["selected_generation_model"] = {"name": model, "reason": reason}

    embedding_model = settings.rag.provider_config.get("embedding_model")
    installed = _installed_models(models)
    manifest["embedding"] = {
        "model": embedding_model,
        "installed": (
            _ollama_name(embedding_model) in installed if embedding_model else None
        ),
        "dim": settings.rag.provider_config.get("embedding_dim"),
        "url": str(settings.rag.provider_config.get("embedding_url", url)),
    }

    queries = _queries()
    # The temporary directory keeps the real data/ store untouched; the
    # retriever's library handle is closed before the directory is removed.
    with tempfile.TemporaryDirectory(prefix="a1-baseline-") as raw_tmp:
        live_settings = _live_settings(settings, tmp=Path(raw_tmp), model=model)
        spy = CountingRetriever(RagRetriever(live_settings))
        try:
            memory = MemoryService(spy, live_settings.rag)
            try:
                history = await _seed_memory(memory)
            except Exception as exc:
                reason = f"{type(exc).__name__}: {exc}"
                manifest["seeding_error"] = reason
                return manifest, {
                    "skipped": f"seeding the live index failed ({reason})"
                }
            builder = _builder(memory, live_settings)
            state = _state(history)
            spy.reset()
            index_context = await _live_retrieval_indexing_context(
                live_settings, memory, builder, state, queries, live_repeats
            )
            index_context["section_call_totals"] = {
                "retrieve_calls": spy.retrieve_calls,
                "index_text_calls": spy.index_calls,
            }
            call_counts = await _live_call_counts(
                spy, memory, builder, state, queries[0]
            )
            generation = await _live_generation(
                live_settings, spy, queries, generation_repeats
            )
        finally:
            await spy.aclose()

    return manifest, {
        "description": (
            "local Ollama (configured or fallback model) and the real "
            "documentation-helper retriever over a temporary vector store; "
            "synthetic corpus only"
        ),
        "retrieval_indexing_context": index_context,
        "embedding_call_counts": call_counts,
        "generation_turn": generation,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Measure the reproducible A1 baseline (offline fakes, live Ollama "
            "and the RAG memory index) and print a JSON report."
        )
    )
    parser.add_argument(
        "--mode",
        choices=("offline", "live", "both"),
        default="both",
        help="benchmark set to run (default: both)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="also write the JSON report to this file",
    )
    parser.add_argument(
        "--no-pytest",
        action="store_true",
        help="skip the full pytest run recorded in the manifest",
    )
    parser.add_argument(
        "--repeats",
        type=int,
        default=DEFAULT_REPEATS,
        help=f"offline samples per measurement (default: {DEFAULT_REPEATS})",
    )
    parser.add_argument(
        "--live-repeats",
        type=int,
        default=DEFAULT_LIVE_REPEATS,
        help=(
            f"live retrieval/indexing/context samples (default: {DEFAULT_LIVE_REPEATS})"
        ),
    )
    parser.add_argument(
        "--generation-repeats",
        type=int,
        default=DEFAULT_GENERATION_REPEATS,
        help=f"live generation samples (default: {DEFAULT_GENERATION_REPEATS})",
    )
    return parser.parse_args(argv)


def _quiet_measured_paths() -> None:
    """Keep per-operation ``INFO`` lines out of the benchmark run.

    Every fact, turn and LLM request logs one ``INFO`` line, which at 200
    repeats would bury the report on stderr. ``ASSISTANT_LOG_LEVEL`` still
    wins when set; the script's own ``tools`` logger stays at ``INFO``.
    """
    if os.getenv(LOG_LEVEL_ENV) is not None:
        return
    logging.getLogger("assistant").setLevel(logging.WARNING)
    get_logger("tools").setLevel(logging.INFO)


async def _run(args: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    logger = get_logger("tools")
    report: dict[str, Any] = {
        "protocol_id": PROTOCOL_ID,
        "corpus_id": CORPUS_ID,
        "query_set_id": QUERY_SET_ID,
        "generated_at": datetime.now(UTC).isoformat(),
        "parameters": {
            "mode": args.mode,
            "offline_repeats": args.repeats,
            "live_repeats": args.live_repeats,
            "generation_repeats": args.generation_repeats,
            "corpus": {
                "persona_facts": FACT_COUNT,
                "global_facts": GLOBAL_FACT_COUNT,
                "turns": TURN_COUNT,
                "history_turns": HISTORY_TURNS,
                "queries": len(_queries()),
            },
            "percentiles": (
                "nearest-rank over sorted samples; the first call of each "
                "offline series is discarded as a warm-up"
            ),
        },
        "git": _git_manifest(),
        "environment": _environment_manifest(),
        "config": _sanitized_config(settings),
        "pytest": None if args.no_pytest else _pytest_manifest(),
        "ollama": None,
        "results": {},
    }
    if args.mode in ("offline", "both"):
        logger.info("offline baseline: %d repeats per measurement", args.repeats)
        report["results"]["offline"] = await _offline_section(settings, args.repeats)
    if args.mode in ("live", "both"):
        logger.info(
            "live baseline: %d live repeats, %d generation repeats",
            args.live_repeats,
            args.generation_repeats,
        )
        manifest, live = await _live_section(
            settings, args.live_repeats, args.generation_repeats
        )
        report["ollama"] = manifest
        report["results"]["live"] = live
    report["memory"] = _memory_manifest()
    return report


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging()
    _quiet_measured_paths()
    logger = get_logger("tools")
    args = _parse_args(argv)
    for name in ("repeats", "live_repeats", "generation_repeats"):
        if getattr(args, name) <= 0:
            logger.error("--%s must be positive", name.replace("_", "-"))
            return 2
    settings = load_settings()
    report = asyncio.run(_run(args, settings))
    payload = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
        logger.info("wrote %s (%d bytes)", args.output, len(payload))
    sys.stdout.write(payload + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
