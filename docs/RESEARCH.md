# Research

**Status:** proposed experimental plan; no results collected here yet.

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
