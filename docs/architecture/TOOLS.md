# Tools and agent behavior

Accepted: one assistant pipeline, no separate persona roles; Markdown writer is an MVP demonstration. Faster Whisper is deferred. Central permission policy and sandbox are outside MVP.

Proposed minimal contract: tool name, description, typed argument schema and execution method returning a structured result. Register built-in tools explicitly; custom implementations may be added through code/registry. Dynamic plugin loading is not required. Model selects tools via supported provider tool calling; core validates name and arguments, executes, appends result, and requests another response. Bound the number of iterations and report failures. No arbitrary shell execution in MVP.

Markdown tool: reuse existing notes code if suitable; constrain output to configured directory, reject path traversal/symlink escapes and avoid unintended overwrite. A tool result must describe actual outcome, not merely intended action. Explicit memory operations may use the same mechanism or an internal application action.

Third-party tools are trusted code running with process permissions. Users are responsible for selecting trusted extensions; authors remain responsible for their own implementation. This is a trust model, not a legal liability guarantee or sandbox. Tool output is untrusted data for the model. Test invalid arguments, unknown tools, execution failures and loop limits.
