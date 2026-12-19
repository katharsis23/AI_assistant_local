# Core and orchestration

Accepted: an Assistant facade/pipeline owns application orchestration independently of FastAPI. A Python caller must be able to initialize and use it without an HTTP server. Use async-first for network I/O and orchestration; synchronous work may remain synchronous when cheap, or be offloaded when blocking.

## Responsibilities
- Load chat and selected persona, persist user messages, construct context.
- Request generation through the LLM contract; optionally execute tool calls and return results to the model.
- Persist the completed response and update memory index according to the memory policy.
- Return a transport-neutral result, including optional expression selection and structured errors.

Implemented flow: validate request → load state → retrieve relevant memory → build structured messages → generate → bounded tool loop if needed → persist response → index completed turn → return result. Exact transaction boundaries and retry behavior are open.

Use one pipeline for chat and agent behavior. Memory and personalization apply regardless of tool availability. A persona is not a role or a separate agent implementation. Models without tool support can still chat. Keep the facade small by delegating context, persistence and tool execution to focused components where useful; do not introduce a protocol for every helper.

## Verification
Test the pipeline with fake providers, without FastAPI, including empty history, provider errors, tool errors and persistence failures. Do not claim a successful write or tool execution when it failed.
