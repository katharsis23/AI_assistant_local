# Manifesto

**Purpose:** architectural principles guiding the project, not a promise to implement every possible feature in the first release.

## Principle statements

- User control and local-first operation.
- Provider independence and modularity.
- Configuration-driven composition.
- Minimalism and incremental development.
- Extensibility and personalization.
- Linux-first development and openness.
- Human accountability in AI-assisted development.

## Detailed explanations

### User control and local-first
Users choose models, storage, enabled tools and configuration. Local execution is preferred; remote APIs remain optional. Remote providers may receive data necessary for their operation and this must be documented.

### Provider independence and modularity
Core logic depends on typed contracts rather than concrete integrations. Components should be replaceable and testable independently where justified. Avoid abstractions without a practical purpose.

### Configuration-driven composition
Configuration selects and configures available components without requiring changes to core logic. Prefer declarative, validated configuration over hidden defaults and hard-coded provider selection.

### Minimalism and incremental development
Implement only functionality justified by current requirements. Keep optional features optional. Prefer working vertical slices to speculative frameworks. Advanced permission policies, sandboxing and distributed execution are outside the initial scope.

### Extensibility and personalization
Document extension contracts so users can implement providers and tools. Support configurable personas and relevant context without coupling the core to a particular model or retrieval implementation.

### Linux-first and openness
GNU/Linux, including NixOS, is the intended target. Windows and macOS are not initial test targets. Source distribution is intended under an open-source license; MIT and GPL remain candidates pending a decision and dependency review.

### Human accountability
AI may assist implementation, testing and documentation. The developer owns requirements, architectural decisions, review and acceptance. Tests and generated code must be independently evaluated.
