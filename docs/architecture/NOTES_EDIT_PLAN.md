# Notes library edit plan

**Purpose:** exact changes required in the Notes AI manager project
(`/home/daniel/Projects/Notes_AI_manager`, Python project `obsidian-master`) so
this assistant can consume it as an **in-process note-generation library**,
exposed as a tool under the unified tool API.

Status: plan only. This document records what must change in the Notes
repository; it does not claim that any of those edits have been made. This
repository keeps FastAPI as its transport (ADR-018, ADR-023); the notes library is
imported in-process, never invoked through its CLI (`note.py`) or `Orchestrator`.

## Interpretation of "remove FastAPI"

The Notes project has **no FastAPI**. Its transport is the CLI (`note.py`) plus the
`Orchestrator` strategy dispatch (`note` / `whisper` / `whisper-note`). The
analogue of the RAG plan's "remove FastAPI" is therefore: **do not use the CLI or
the `Orchestrator` as the integration surface.** The assistant imports the note
pipeline in-process. The CLI, `Orchestrator`, `dev_tools.py` and the Whisper module
may stay in the Notes repository for standalone use, but the assistant never calls
them.

## Target boundary (what the assistant needs)

The assistant's `notes/` adapter will depend on one generation surface. The
library keeps `Planner -> Writer -> Validator -> (revision)` intact but exposes it
through a typed, generation-oriented facade — today's `NotePipeline`, given an
injectable LLM/context boundary (illustrative; exact signatures are deferred, per
`ARCHITECTURE.md`):

```python
class NotePipeline:
    def __init__(
        self,
        *,
        planner_llm: LLMClient,
        writer_llm: LLMClient,
        validator_llm: LLMClient,
        context_provider: ContextProvider | None = None,  # defaults to empty context
        max_revisions: int = 1,
    ): ...

    async def generate(self, source: Source) -> NoteResult | None: ...
    async def generate_and_save(
        self, source: Source
    ) -> Path | None: ...  # standalone only
```

`Source(kind="topic" | "transcript", text, language, instruction)` already exists.
`NoteResult` is a **new typed model** (edit 5) replacing the plain `dict` that
`NotePipeline.generate()` returns today. `generate()` performs **no** file writes;
persistence stays in `generate_and_save()` for standalone use. `context_provider`
is a small seam (just `get_existing_context_v2() -> VaultContext`) so the pipeline
can generate without an Obsidian vault on disk; `VaultManager` is one
implementation. The assistant-side `NoteGenerator` protocol (see *Assistant-side
integration*) is a thinner, topic-based view over this facade.

No generation in the assistant happens on the chat-LLM path: the notes pipeline
keeps its own raw-completion `OllamaClient` (`/api/generate`), which is a different
contract from this repository's chat-based `LLMProvider` (ADR-022).

## Current state (verified in source)

| File | What exists today | Gap |
|---|---|---|
| `pyproject.toml` | flat tree; `py-modules = ["note", "git_client", "dev_tools"]`; `packages = ["ai", "ai.notes", "ai.whisper", "config", "models", "vault"]`; script `note = "note:main"` | top-level names `ai`, `config`, `models`, `vault` are generic and collide when installed; no `__init__.py` anywhere (implicit namespace packages) |
| `ai/notes/note_pipeline.py` | `NotePipeline(llm_planner, llm_writer, llm_validator, vault_manager, max_revisions=1)`; `generate()` → plain `dict`; `generate_and_save()` | returns a `dict`; requires a `VaultManager`; calls `self.writer.revise(...)` which does not exist; `console.print` everywhere; vault context fetched twice |
| `ai/notes/note_writer.py` | `generate_content(plan, context, source) -> str \| None`; typed `llama_client: OllamaClient` | **no `revise()`** although the pipeline calls it; `print()` on error; concrete `OllamaClient` type |
| `ai/notes/note_planner.py` | `generate_plan(raw_text, source) -> NotePlan \| None`; keyword `get_related_files()` pre-filter | fetches vault context again (second index sync); `print()`; concrete type; docstring notes a future embedding search |
| `ai/notes/note_validator.py` | `validate(raw_text, plan, content, context, source=None) -> ValidationResult \| None` | `print()`; concrete type |
| `ai/notes/llm.py` | `OllamaClient(url, model_name, num_ctx, num_predict)`; `query(prompt, is_json, temperature)`; `POST .../api/generate` | prints the whole prompt and response to the console; raises raw transport errors; no `LLMClient` Protocol |
| `config/config.py` | Pydantic `Config` with `notes` / `whisper` / `dev_tools`; **`config = Config()` at import time** | import-time I/O and a module global; `model_name` is really the writer model; `system_prompt` is legacy/unused |
| `vault/vault.py` | `VaultManager.get_existing_context_v2()`; `save_note(dict) -> Path \| None` | `save_note` takes an untyped dict, `mkdir`s the model-chosen folder and **overwrites** `{title}.md` with no path/overwrite guard; `console.print`; hard-wired git + index sync |
| `ai/whisper/client.py` | imports the `config` global at module import; lazily imports `faster_whisper` | pulls import-time config; audio stack (deferred) |
| `tests/` | `conftest.py` inserts the project root on `sys.path`; `FakeLLMClient` duck-types `query()` | tests rely on namespace packages instead of an installed package |

## Required edits

1. **Repackage under one namespace (prerequisite).**
   Move `ai/`, `config/`, `models/`, `vault/`, `git_client.py`, `dev_tools.py` and
   `note.py` under one top-level package (default `note_manager/`, see D1), add
   `__init__.py` files, and rewrite imports (`from models.note_models import ...`
   → `from note_manager.models.note_models import ...`). Update
   `[tool.setuptools]` (`packages = [{include = "note_manager"}]`), the
   `[project.scripts]` entry point (`note_manager.cli:main`), ruff
   `known-first-party`, coverage `source`, and the `sys.path` hack in
   `tests/conftest.py`. This mirrors the RAG plan's prerequisite: generic
   top-level module names break once the project is installed as a library.

2. **Remove import-time configuration.**
   Delete `config = Config()` from `config/config.py`. Build `Config` once in the
   CLI composition root (`note.py`) and inject the resulting settings; the library
   takes settings and LLM clients as arguments, so importing it performs no I/O
   (ADR-007, `DEV_RULES.md`). `WhisperClient` must not import the global
   `config` at module scope either.

3. **Formalize the LLM boundary.**
   Add an `LLMClient` Protocol (`async query(prompt, *, is_json, temperature) -> str`)
   and type `NotePlanner` / `NoteWriter` / `NoteValidator` against it instead of
   `OllamaClient`. Keep `OllamaClient` as the default implementation. Do **not**
   reuse this repository's chat-based `LLMProvider`: the notes pipeline calls the
   raw-completion `/api/generate` endpoint with its own per-stage models
   (ADR-022 keeps providers and vendor config separate). Make the verbose console
   diagnostics opt-in (`debug` flag) rather than always on.

4. **Library-ify output.**
   Replace `rich.console.Console().print` and `print(...)` in
   `note_pipeline.py`, `note_planner.py`, `note_writer.py`, `note_validator.py`,
   `llm.py` and `vault.py` with module `logging` calls. `rich` and bare `print`
   belong to the CLI; a library must not write to stdout, and the assistant must be
   able to capture diagnostics through logging.

5. **Return a typed result.**
   Replace the `dict` from `generate()` with a `NoteResult` model (`title`,
   `kind` (the plan `type`), `folder`, `tags`, `backlinks`, `content`,
   `validation: ValidationResult | None`). Teach `generate_and_save()` and
   `VaultManager.save_note()` to consume `NoteResult` (or an explicit
   `to_note_dict()`), not an ad-hoc mapping. Update `tests/test_pipeline.py` from
   `result["title"]` to attribute access.

6. **Fix the broken revision path.**
   `NotePipeline.generate()` calls `self.writer.revise(...)`, but `NoteWriter` has
   no such method, so any `major` / `critical` issue raises `AttributeError`
   (currently hidden by a `strict` `xfail` in `tests/test_pipeline.py`). The owner
   must pick who owns revision — the test docstring states revision is the
   **Validator's** responsibility:
   - (a) **Validator-owned:** add `NoteValidator.revise(content, validation, plan, source)`
     and call it from the pipeline; or
   - (b) **Writer-owned:** implement `NoteWriter.revise(content, plan, validation, context)`.
   Whichever is chosen, remove the `xfail` and pass `source=source` to the
   re-validation `validate(...)` call — the pipeline currently drops it, which
   loses transcript fidelity on the second pass.

7. **Fetch vault context once.**
   `NotePipeline.generate()` and `NotePlanner.generate_plan()` both call
   `get_existing_context_v2()`, each triggering `VaultIndexer.sync()`. Fetch it
   once in the pipeline and pass it into the planner / writer / validator. Add a
   small `ContextProvider` seam (`get_existing_context_v2() -> VaultContext`,
   default empty) so the pipeline generates without an Obsidian vault on disk;
   `VaultManager` stays the standalone implementation.

8. **Saving guards (EC-05 analogue).**
   `VaultManager.save_note()` creates a folder chosen by the model and overwrites
   `{title}.md` unconditionally. Before writing: reject a `folder` that escapes the
   vault root (path and symlink containment) and refuse to silently overwrite (pick
   a unique name or raise). Keep the always-on `ai-generated` tag explicit. The
   assistant-side save path reuses the same policy when writing to
   `notes.output_dir` (D4).

9. **Decoupling contract.**
   The library defines its own `Source`, `NotePlan`, `ValidationResult`,
   `NoteResult` and imports **nothing** from `assistant`. The assistant's
   `notes/notes_adapter.py` maps the library `NoteResult` to an assistant-side
   `NoteResult` DTO and wraps the pipeline behind a `NoteGenerator` Protocol. If a
   library call blocks, the adapter runs it through `asyncio.to_thread`.

10. **Whisper stays deferred (ADR-013).**
    Keep `ai/whisper/client.py` for standalone use, but keep it out of the public
    `note_manager` surface so importing the library never requires
    `faster_whisper`. The assistant's notes tool accepts a topic (and later an
    explicit transcript); it never records or transcribes audio (EC-06).

Minor, non-blocking: `note.py`'s epilog advertises `--save-transcript`, but the
`whisper-note` parser never defines it — fix while touching the CLI.

## Assistant-side integration (this repository)

This half lives here, not in the Notes repository.

- **Package `src/assistant/notes/`:**
  - `protocol.py` — `NoteGenerator` Protocol
    (`async generate(topic: str, instruction: str | None = None) -> NoteResult | None`).
  - `notes_adapter.py` — `NoteAdapter` implements `NoteGenerator`; owns the
    library `NotePipeline` and its three `LLMClient`s; maps the library
    `NoteResult` to the assistant DTO; enforces `notes.output_dir` containment
    (EC-05).
  - `service.py` — `NotesService` builds the adapter from `settings.notes` (mirror
    of `MemoryService`); constructed lazily so startup makes no network call
    (ADR-022 "capabilities are declared, not probed").
- **Model:** add `NoteResult` (Pydantic) to `src/assistant/models.py`
  (`title`, `kind`, `folder`, `tags`, `backlinks`, `content`,
  `score: float | None`, `valid: bool | None`, `path: Path | None`).
- **Settings:** add a `NotesSettings` group and a `notes` field on `Settings`:
  ```python
  class NotesSettings(BaseModel):
      enabled: bool = False
      output_dir: Path = Path("data/notes")
      provider_config: dict[str, Any] = Field(default_factory=dict)
  ```
  Vendor values (`ollama_url`, `model_planner`, `model_writer`, `model_validator`,
  `num_ctx`, `num_predict`) live in `provider_config`, so adding a notes backend
  never changes `NotesSettings` (ADR-022 pattern). Note the Notes project today
  reuses `model_name` as the writer model; expose it as `model_writer` here.
- **Capability + facade (ADR-020):** extend `ToolContext` with
  `generate_note: GenerateNote`
  (`Callable[[str, str | None], Awaitable[NoteResult]]`), populate it in
  `Assistant._tool_context`, and add
  `Assistant.generate_note(topic, instruction=None) -> NoteResult` delegating to
  `NotesService`. This mirrors `remember` / `_remember_fact`; tools never import
  the notes library. Update any test that builds `ToolContext` directly.
- **Tool:** `src/assistant/tools/generate_note.py` — `GenerateNoteArgs(topic,
  instruction)` and `GenerateNoteTool` (calls `context.generate_note(...)`, returns
  a short `ToolResult`). Add `ToolName.generate_note` to `src/assistant/registry.py`,
  register it in `TOOLS_REGISTRY` (`bootstrap.py`), and enable it through
  `tools.enabled`.
- **No RAG wiring:** the notes pipeline keeps its own keyword `VaultIndexer`
  context; this repository's `RagRetriever` / `MemoryService` is not passed in.
  Semantic vault retrieval (embedding the vault) is a future library improvement
  (the `get_related_files` docstring anticipates it) and is out of scope.
- **Tool output budget (EC-13):** the tool returns a short confirmation (title +
  path), not the full note body, so a long note never floods the chat history.

## Tests to add

In the Notes project:

- `generate()` returns a typed `NoteResult` and writes nothing to stdout (caplog)
- a `NoteResult` round-trips into `save_note()` and keeps YAML frontmatter
- revision path: a `major` issue triggers exactly one revision and two `validate`
  calls with `source` preserved (the `xfail` is removed)
- no vault on disk: the default `ContextProvider` yields an empty `VaultContext`
  and generation still succeeds
- `save_note()` rejects a folder escaping the vault root and does not silently
  overwrite
- importing the library performs no config I/O, imports no `assistant` and needs
  no `faster_whisper`
- `FakeLLMClient` satisfies the `LLMClient` Protocol

In this repository:

- `NoteAdapter` maps a fake library result to the assistant `NoteResult`
- `GenerateNoteTool` returns `ok=False` when generation yields `None` (EC-04)
- `ToolContext.generate_note` is wired through `Assistant._tool_context`
- the save path stays inside `notes.output_dir` (EC-05)

## Out of scope

- The Notes CLI (`note.py`), `Orchestrator`, `dev_tools.py` and git integration
  stay for standalone use; the assistant never calls them.
- Whisper / audio capture and transcription (ADR-013, EC-06).
- RAG or embeddings for vault retrieval, and any shared database between notes and
  memory.
- A FastAPI surface in the Notes project (it has none and needs none).

## Acceptance criteria

- The assistant `generate_note` flow produces a note through the in-process
  library, with no CLI/`Orchestrator` call and no HTTP to a notes service.
- The library installs and imports as one package, performs no import-time I/O and
  imports nothing from `assistant`.
- `generate()` returns a typed `NoteResult`; the revision path no longer raises
  `AttributeError` and preserves `source`.
- Saved files stay inside the configured output directory and are never silently
  overwritten (EC-05).
- Importing the library never requires `faster_whisper`.

## Open decisions

- **D1 — package name.** `note_manager` (default) vs `obsidian_master`/`notes`.
  Affects every import and the setuptools/ruff/coverage config.
- **D4 — save target.** Default: save to this repository's `notes.output_dir` under
  EC-05 guards (not into a live Obsidian vault). Alternative: point `VaultManager`
  at a real vault and let the library save and git-commit; needs `notes.vault_path`.
- **D6 — revision owner.** Validator-owned (the test's stated intent) vs
  Writer-owned; decide before deleting the `xfail`.

## References

- [ADR-018 / ADR-023](../DECISIONS.md) — FastAPI stays in this repository;
  libraries are consumed in-process.
- [ADR-020 / ADR-022](../DECISIONS.md) — `ToolContext` capabilities and vendor
  settings in `provider_config`.
- [ADR-013](../DECISIONS.md) — Whisper deferred.
- [TOOLS.md](TOOLS.md) — tool API and `ToolContext` capabilities.
- [RAG_EDIT_PLAN.md](RAG_EDIT_PLAN.md) — the parallel plan for the retrieval library.
- [EDGE_CASES.md](../EDGE_CASES.md) — EC-04, EC-05, EC-06, EC-13.
