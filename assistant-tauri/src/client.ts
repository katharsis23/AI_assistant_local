// Transport-independent client contract (ADR-026).
// DTOs mirror the Pydantic models in src/assistant/models.py one-to-one so the
// TS, Rust and Python sides agree on field names; no view imports backend code.
export type Role = 'system' | 'user' | 'assistant' | 'tool';
export interface ToolCall { id: string; name: string; arguments: Record<string, unknown> }
export interface Message { role: Role; content: string; tool_calls: ToolCall[]; tool_call_id: string | null }
export interface Persona { id: string; name: string; description: string; personality: string; system_prompt: string; default_expression: string; expressions: Record<string, string> }
export interface Chat { id: string; persona_id: string; created_at: string }
export interface StoredMessage { id: string; chat_id: string; message: Message; created_at: string }
export interface ExpressionEvent { expression_id: string; image_ref: string | null; fallback_used: boolean }
export interface ToolEvent { tool_name: string; ok: boolean; summary: string }
export interface ChatResult { chat_id: string; message: StoredMessage; expression: ExpressionEvent | null; tool_events: ToolEvent[]; warnings: string[] }
export interface MemoryEntry { id: string; persona_id: string | null; text: string; created_at: string }
export interface HealthReport { llm_ok: boolean; database_ok: boolean; retriever_ok: boolean; details: Record<string, string> }
export interface GenerationOptions { temperature: number; top_p: number; max_tokens: number | null; stop: string[]; available_expressions: Record<string, string> | null }
export interface DiagnosticsReport { llm_provider: string; llm_model: string; api_key_configured: boolean; tool_calling: boolean; structured_output: boolean; streaming: boolean; context_window: number | null; options: GenerationOptions; max_output_tokens: number; context_budget_tokens: number; reserved_output_tokens: number; room_tokens: number; history_limit: number; database_provider: string; retriever: string; rag_top_k: number; few_shot_examples: boolean }
export interface ChatRequest { chat_id?: string | null; persona_id: string; text: string }

// B6: `POST /chat/stream` (Server-Sent Events) sends these DTOs. The Tauri
// client reads the stream in Rust (`chat_stream`) and pushes each frame over a
// Tauri `Channel`; `MockClient` replays the same events in memory. `error`
// never reaches `onEvent`: like the Python client, the frame becomes the
// rejected `BackendError`.
export type StreamEventType = 'delta' | 'tool' | 'done' | 'error';
export interface ErrorResponse { code: string; message: string }
export interface ChatStreamEvent { type: StreamEventType; text: string; tool_event: ToolEvent | null; result: ChatResult | null; error: ErrorResponse | null }

// Stable error codes travel in the shared {code, message} envelope; a failed
// invoke rejects with the same shape, which this error surfaces unchanged.
export class BackendError extends Error {
  code: string;
  constructor(code: string, message: string) {
    super(message);
    this.name = 'BackendError';
    this.code = code;
  }
}

// The client mirrors the Python ``AssistantClient`` protocol / ``Assistant``
// facade; realisations (Tauri, mock) implement it and views depend on it only.
export interface AssistantClient {
  health(): Promise<HealthReport>;
  diagnostics(): Promise<DiagnosticsReport>;
  listChats(): Promise<Chat[]>;
  createChat(personaId: string): Promise<Chat>;
  deleteChat(id: string): Promise<void>;
  history(id: string, limit?: number): Promise<StoredMessage[]>;
  send(id: string, personaId: string, text: string): Promise<ChatResult>;
  // Streamed turn (B6): `onEvent` receives each `delta` and `tool` event as it
  // arrives plus the closing `done`; the promise resolves with the `done`
  // result and rejects with `BackendError` for a pre-flight failure or a
  // mid-stream error frame. Sending the same turn twice would persist two
  // user messages, so a view picks one of `send` / `sendStream` per turn.
  sendStream(id: string, personaId: string, text: string, onEvent: (event: ChatStreamEvent) => void): Promise<ChatResult>;
  listPersonas(): Promise<Persona[]>;
  getPersona(id: string): Promise<Persona>;
  savePersona(p: Persona): Promise<Persona>;
  deletePersona(id: string): Promise<void>;
  listMemories(personaId?: string): Promise<MemoryEntry[]>;
  remember(text: string, personaId?: string): Promise<MemoryEntry>;
  deleteMemory(id: string): Promise<void>;
}

export const blankPersona = (): Persona => ({ id: crypto.randomUUID(), name: '', description: '', personality: '', system_prompt: '', default_expression: 'neutral', expressions: {} });
