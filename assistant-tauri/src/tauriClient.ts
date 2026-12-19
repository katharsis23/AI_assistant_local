// Native realisation of ``AssistantClient``: thin Tauri commands that speak
// HTTP over the backend's Unix socket in Rust. Browser fetch cannot reach a
// UDS, so the transport stays behind these commands (ADR-023/ADR-026).
import { invoke } from '@tauri-apps/api/core';
import { BackendError, type AssistantClient, type Chat, type ChatResult, type DiagnosticsReport, type HealthReport, type MemoryEntry, type Persona, type StoredMessage } from './client';

// A failed command rejects with the backend's {code, message} envelope; keep it
// typed so views can show ``code`` and the message without parsing strings.
function toError(error: unknown): BackendError {
  if (error && typeof error === 'object' && 'code' in error && 'message' in error) {
    const envelope = error as { code: unknown; message: unknown };
    return new BackendError(String(envelope.code), String(envelope.message));
  }
  return new BackendError('transport_error', typeof error === 'string' ? error : 'The assistant backend could not be reached.');
}

// Log the command name and duration only: arguments may carry chat text, and
// the Rust side already logs the UDS status. Errors keep the backend code.
async function call<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  const started = performance.now();
  try {
    const result = await invoke<T>(command, args);
    console.debug(`[client] ${command} ok (${(performance.now() - started).toFixed(1)} ms)`);
    return result;
  } catch (error) {
    const failure = toError(error);
    console.error(`[client] ${command} failed: ${failure.code}: ${failure.message}`);
    throw failure;
  }
}

export class TauriClient implements AssistantClient {
  health(): Promise<HealthReport> { return call<HealthReport>('health'); }
  diagnostics(): Promise<DiagnosticsReport> { return call<DiagnosticsReport>('diagnostics'); }
  listChats(): Promise<Chat[]> { return call<Chat[]>('list_chats'); }
  createChat(personaId: string): Promise<Chat> { return call<Chat>('create_chat', { personaId }); }
  deleteChat(id: string): Promise<void> { return call<void>('delete_chat', { chatId: id }); }
  history(id: string, limit = 50): Promise<StoredMessage[]> { return call<StoredMessage[]>('get_history', { chatId: id, limit }); }
  send(id: string, personaId: string, text: string): Promise<ChatResult> { return call<ChatResult>('chat', { chatId: id, personaId, text }); }
  listPersonas(): Promise<Persona[]> { return call<Persona[]>('list_personas'); }
  getPersona(id: string): Promise<Persona> { return call<Persona>('get_persona', { personaId: id }); }
  savePersona(persona: Persona): Promise<Persona> { return call<Persona>('save_persona', { persona }); }
  deletePersona(id: string): Promise<void> { return call<void>('delete_persona', { personaId: id }); }
  listMemories(personaId?: string): Promise<MemoryEntry[]> { return call<MemoryEntry[]>('list_memories', { personaId: personaId ?? null }); }
  remember(text: string, personaId?: string): Promise<MemoryEntry> { return call<MemoryEntry>('remember', { text, personaId: personaId ?? null }); }
  deleteMemory(id: string): Promise<void> { return call<void>('delete_memory', { memoryId: id }); }
}
