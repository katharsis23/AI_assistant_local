# Agent context index

Use this file as a routing table, not as a substitute for the referenced documents. Load only the relevant sections; follow links when needed. Never assume an unread requirement is satisfied.

| Task | Read |
|---|---|
| Any code change | [Development rules](DEV_RULES.md), relevant [edge cases](EDGE_CASES.md) |
| Commits, branches, releases | [Workflow](WORKFLOW.md) |
| Architecture or component boundaries | [Manifesto](MANIFESTO.md), [architecture index](ARCHITECTURE.md), [decisions](DECISIONS.md) |
| New provider | [Providers](architecture/PROVIDERS.md), [configuration](architecture/CONFIGURATION.md), development rules |
| Tool or agent loop | [Tools](architecture/TOOLS.md), [core](architecture/CORE.md), relevant edge cases |
| Notes or Obsidian vault | [Notes edit plan](architecture/NOTES_EDIT_PLAN.md), [Tools](architecture/TOOLS.md), relevant edge cases |
| Memory or context | [Memory](architecture/MEMORY.md), [persistence](architecture/PERSISTENCE.md), [RAG edit plan](architecture/RAG_EDIT_PLAN.md) |
| Persona or expression | [Personas](architecture/PERSONAS.md), relevant persistence/UI sections |
| Database | [Persistence](architecture/PERSISTENCE.md), provider contracts |
| API or GUI | [Transport/UI](architecture/TRANSPORT_UI.md), [clients](architecture/CLIENTS.md), [Qt client](architecture/QT_CLIENT.md), relevant core section |
| Client contract or a new client | [Clients](architecture/CLIENTS.md), [Transport/UI](architecture/TRANSPORT_UI.md), [decisions](DECISIONS.md) |
| Logging or diagnosing a 500 | [Transport/UI logging](architecture/TRANSPORT_UI.md#logging), [README logging](../README.md#logging), [decisions](DECISIONS.md) |
| Experiments or model selection | [Research](RESEARCH.md) |
| Planning | [TODO](../TODO.md) |
| Environment or dependencies | Development rules, root `shell.nix`, `pyproject.toml`, `scripts/precommit.sh` (hook runner) |

## Context loading

1. Identify the task and affected files.
2. Read the applicable rules and headings from the table above.
3. Search for relevant symbols and inspect their callers and tests; avoid unrelated files and generated artifacts.
4. Load additional sections only when necessary. Re-read changed rules before proceeding.
5. Report missing context or conflicting requirements rather than inventing decisions.

Explicit human instructions take precedence over proposed documentation. Do not silently override accepted decisions; request approval for changes. Keep this index current when documentation is moved or split.
