# Research

**Status:** proposed experimental plan. A preliminary read-only baseline is recorded in [Baseline (v0.1.1-alpha)](#baseline-v011-alpha); the full, reproducible A1 baseline (protocol `a1-baseline-v1`) is recorded in [`A1 baseline protocol`](#a1-baseline-protocol-a1-baseline-v1-19122026).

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

Preliminary read-only baseline captured on 19.12.2026 while on `dev` at commit `495c0e95`. This is **not** the full A1 protocol (no fixed labelled query set and no committed reproducible script); it records only what was measured directly, and no private text was captured. It is kept for the exploratory `TokenEstimator` and single-call embedding numbers; the reproducible A1 run is the section below.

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

## A1 baseline protocol (`a1-baseline-v1`, 19.12.2026)

The first full A1 baseline captured with the committed script
[`scripts/benchmark_baseline.py`](../scripts/benchmark_baseline.py). This
supersedes the preliminary read-only baseline above: it has a fixed corpus, a
fixed query set, repeat counts, p50/p95, embedding call counts and the full
`pytest` output, and it can be re-run. D4 repeats exactly this protocol after
optimisation.

### Reproducibility manifest

- **Protocol / corpus / query set:** `a1-baseline-v1` / `a1-synthetic-v1` /
  `a1-synthetic-queries-v1`; only synthetic text is sent or measured.
- **Commit:** `c326af88f3580add8131168be18969fe799a2cab` on `dev`
  (`feature(benchmark): add the reproducible A1 baseline script`); the tree had
  one unrelated unstaged edit (`docs/DEVELOPMENT_SPEC.md`, roadmap row).
- **Command:** `nix-shell --run "poetry run python scripts/benchmark_baseline.py \
  --mode both --output /tmp/baseline-a1.json"` (run here through the in-project
  `.venv/bin/python`, the same interpreter `poetry run` resolves to).
- **Corpus:** 10 persona facts, 10 global facts, 20 completed turns (the last 10
  turns form the context history), 12 queries; `top_k=5`.
- **Sampling:** 200 offline samples per measurement, 5 live
  retrieval/indexing/context samples, 3 live generation samples after one
  discarded warm-up; the first call of every offline series is a discarded
  warm-up; percentiles are nearest-rank over sorted samples.
- **Generation config:** temperature 0.7, top_p 1.0, max_tokens unset; context
  budget 8192 tokens with 1024 reserved for output; history limit 20.
- **Environment:** NixOS, Linux 6.18.45 x86_64, 12 logical CPUs (AMD Ryzen 5
  7500F), 30.93 GiB RAM, Python 3.13.15; `ai-framework-assistant` 0.1.0,
  `documentation-helper` 0.2.0, pydantic 2.14.4, pydantic-settings 2.16.4,
  httpx 0.29.0, fastapi 0.167.0, pytest 9.2.0, ruff 0.17.7, mypy 2.4.1.
- **Models:** Ollama 0.32.14; generation `mistral-nemo:12b-instruct-2407-q4_0`
  (digest `e7e06d10…`, 7.07 GB, the configured `llm.model`, not a fallback);
  embedding `bge-m3` (`bge-m3:latest`, digest `79076464…`, 1.16 GB, 1024 dim);
  LLM endpoint `http://0.0.0.0:11434`, embedding endpoint
  `http://localhost:11434`. The vector store is a temporary SQLite file removed
  after the run (`data/rag_store.db` is untouched).

### Test suite (`python -m pytest -q`)

`172 passed, 1 warning in 5.28s` (returncode 0). The single warning is a
third-party `StarletteDeprecationWarning` from FastAPI's `TestClient` import.

### Offline benchmarks (in-process fakes)

These measure Python orchestration only (token estimate, budget, persistence of
one turn) — no model and no embedding round-trip.

| Measurement | n | p50 (ms) | p95 (ms) | min (ms) | max (ms) | mean (ms) |
| --- | --- | --- | --- | --- | --- | --- |
| Context build (recall + budget) | 200 | 0.161 | 0.173 | 0.158 | 0.209 | 0.163 |
| Retrieval (`recall_facts` + `recall_dialogue`) | 200 | 0.091 | 0.096 | 0.090 | 0.102 | 0.092 |
| Indexing one turn | 200 | 0.005 | 0.006 | 0.005 | 0.013 | 0.006 |
| Complete `Assistant.chat` turn | 200 | 0.187 | 0.376 | 0.180 | 0.508 | 0.206 |

Embedding call counts per turn: 3 `retrieve` + 1 `index_text` = **4** estimated
embedding calls.

### Live benchmarks (Ollama + real documentation-helper)

One retrieval sample is `recall_facts` (2 filtered searches) plus
`recall_dialogue` (1 search); the first ("cold") sample is reported separately
from the warm series. Context build is a full `ContextBuilder.build` over the
seeded corpus.

| Measurement | n | p50 (ms) | p95 (ms) | min (ms) | max (ms) | mean (ms) |
| --- | --- | --- | --- | --- | --- | --- |
| Retrieval (cold, first sample) | 1 | — | — | 507.304 | 507.304 | 507.304 |
| Retrieval (warm) | 5 | 517.061 | 532.716 | 509.326 | 532.716 | 518.844 |
| Indexing one turn | 5 | 199.366 | 214.786 | 193.793 | 214.786 | 202.754 |
| Context build | 5 | 540.157 | 547.290 | 480.969 | 547.290 | 529.545 |
| Complete `/chat` turn (after warm-up) | 3 | 9500.718 | 9588.144 | 9277.879 | 9588.144 | 9455.580 |

Embedding call counts (counted by the retriever spy, one call per retrieve and
per index): recall 3, context build 3, `index_turn` 1; a complete turn issues
**4 embedding calls** (3 searches + 1 turn index). The measured section made 36
`retrieve` and 5 `index_text` calls in total, as the protocol prescribes.

### Memory

Assistant process at the end of the run: peak RSS 78.18 MiB, current RSS
79.03 MiB. This is the Python process only — the Ollama server (model weights,
KV cache) is a separate process and is not included.

### Interpretation and limitations

- Live retrieval (~517 ms) is dominated by three embedding round-trips at
  ~170 ms each, which confirms the D1 hypothesis (one query is embedded three
  times per turn); context build adds ~20–25 ms of orchestration on top.
- A live turn (~9.5 s) is dominated by generation on the 12B model; retrieval is
  ~5% of it. Faster retrieval alone therefore cannot be claimed to speed up
  end-to-end latency by a multiple — D4 must report both numbers.
- Indexing one turn (~200 ms) is a single embedding call.
- "Cold" retrieval only means the first measured recall in this process: the
  `bge-m3` model was already loaded in Ollama by the seeding phase, so model
  load time (~2.5 s per the preliminary baseline) is not included. The
  generation warm-up that loads the 12B model is discarded and not reported.
- Generation n=3 on one machine and one model; treat p95 as indicative, not as a
  population estimate. The offline numbers are pure Python and should be read
  as the orchestration floor.
- Raw JSON with the full manifest and pytest output was written to
  `/tmp/baseline_a1.json` for this commit and is not versioned; re-running the
  documented command reproduces it.

## Researches

### Proving the daemon is indeed independent on client

The actual matter is to prove that daemon inverses the dependency from client and use an abstraction to isolate the realization of the concrete client. This is made by `ClientAdapter` in `src/assistant/adapters/client.py` and `AssistantClient` protocol. Firstly, the idea was to make the main client in QT/QML and we actually started worked on that in `client/qt` branch. But due to lack of personal experience to this framework and complicated dependencies in NixOs i switched to Tauri in `client/tauri`. 

**Prognose of experiment**: The daemon code will not be affected by changing the client

**Reality**: Reality proves the prognose is correct

**Proof**: Commit history in `client/tauri` branch

### Adding new LLM provider of Deepseek

### Adding new tool (set_expression)