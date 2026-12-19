# Research

**Status:** proposed experimental plan; a preliminary baseline (not yet the full A1 protocol) is recorded in [Baseline (v0.1.1-alpha)](#baseline-v011-alpha) below.

## Main question

Which model and prompt configurations best satisfy the intended user's assistant tasks under available resource constraints?

## Minimum experiment

Compare a small set of feasible models on the same fixed scenarios: conversation/persona adherence, note summarization and tool calling. Select a baseline and compare two prompt variants on a fixed model. Keep model comparisons and prompt comparisons separate where possible. RAG ablation is optional if time permits.

## Evaluation

| Scenario | Measures |
|---|---|
| Conversation / persona | Relevance, consistency and adherence to predefined rubric |
| Notes | Coverage of source facts, factual errors, structure |
| Tool calling | Correct tool and arguments, successful completion |
| Resource use | Latency, peak RAM/VRAM where measurable, token usage where available |

Use fixed inputs and acceptance criteria, repeat stochastic runs where feasible, and record model versions, quantization, prompts, parameters, hardware and software versions. Report subjective ratings as such; do not generalize personal preferences to all users. Remote and local measurements are not directly equivalent for hardware use.

## Experiment record

For each experiment record ID, hypothesis, dataset/scenarios, configuration, procedure, raw results, interpretation and limitations. Store larger results separately and link them here. Never fabricate measurements.

## AI-assisted development

 A controlled comparison of development workflows is optional, not a required second research project.


## Baseline (v0.1.1-alpha)

Preliminary read-only baseline captured on 19.12.2026 while on `dev` at commit `495c0e95`. This is **not** the full A1 protocol yet (no fixed labelled query set and no committed reproducible script); it records only what was measured directly, and no private text was captured.

### Environment

- OS: NixOS (x86_64)
- Python: 3.13.15
- `documentation-helper`: 0.2.0
- Embedding model: `bge-m3` (1024-dim), served by Ollama at `http://localhost:11434`
- Vector store: `data/rag_store.db`
- Test suite: 172 passed, 0 skipped, 0 failed (~6 s, `pytest -q`)

### TokenEstimator (`ceil(chars / 4)` heuristic)

200 000 calls per sample:

| Sample | Chars | Estimate | 200k calls | Per call |
| --- | --- | --- | --- | --- |
| Ukrainian | 127 | 32 | 156.3 ms | 0.78 µs |
| English | 111 | 28 | 136.5 ms | 0.68 µs |
| JSON tool schema | 255 | 64 | 186.2 ms | 0.93 µs |

Note: the `chars / 4` heuristic can under-estimate Ukrainian (Cyrillic) tokens; see `DEVELOPMENT_SPEC.md` G1.

### RAG retrieval latency (live `bge-m3`)

One `retrieve(query, top_k=5, filters={"kind": "fact"})` call against a small store (1 chunk returned per query):

| Run | Query chars | Chunks | Latency |
| --- | --- | --- | --- |
| cold (first, model load) | 36 | 1 | 2409.2 ms |
| cold | 37 | 1 | 149.8 ms |
| cold | 23 | 1 | 159.5 ms |
| warm | 36 | 1 | 146.6 ms |
| warm | 37 | 1 | 153.9 ms |
| warm | 23 | 1 | 166.0 ms |

Interpretation: the first call includes model loading (~2.4 s); subsequent calls are ~150–160 ms and are dominated by a single `POST /api/embed` round-trip. A turn that triggers `recall_facts` (2 searches) and `recall_dialogue` (1 search) therefore issues 3 embedding calls (~450 ms warm) before generation — the motivation for D1. These are single-run wall-clock samples, not p50/p95 over repeats.

### Procedural notes and limitations

- Captured with an exploratory local script (not yet committed); a committed benchmark script and fixed query set remain part of A1.
- Latencies are single samples and are sensitive to model warm-up and machine load.
- Only chunk counts and timings were logged; no user text was recorded.

## Researches

### Proving the daemon is indeed independent on client

The actual matter is to prove that daemon inverses the dependency from client and use an abstraction to isolate the realization of the concrete client. This is made by `ClientAdapter` in `src/assistant/adapters/client.py` and `AssistantClient` protocol. Firstly, the idea was to make the main client in QT/QML and we actually started worked on that in `client/qt` branch. But due to lack of personal experience to this framework and complicated dependencies in NixOs i switched to Tauri in `client/tauri`. 

**Prognose of experiment**: The daemon code will not be affected by changing the client

**Reality**: Reality proves the prognose is correct

**Proof**: Commit history in `client/tauri` branch

### Adding new LLM provider of Deepseek

### Adding new tool (set_expression)