// Browser-only preview realisation of ``AssistantClient`` (no Tauri runtime).
// It keeps the same DTOs as the backend so views never branch on the client.
import { blankPersona, type AssistantClient, type Chat, type ChatResult, type ChatStreamEvent, type DiagnosticsReport, type HealthReport, type MemoryEntry, type Message, type Persona, type StoredMessage, type ToolEvent } from './client';

const now = () => new Date().toISOString();
const stored = (chat_id: string, role: Message['role'], content: string): StoredMessage => ({ id: crypto.randomUUID(), chat_id, message: { role, content, tool_calls: [], tool_call_id: null }, created_at: now() });

export class MockClient implements AssistantClient {
  private personas: Persona[] = [{ ...blankPersona(), id: 'astra', name: 'Astra', description: 'Your local intelligence companion', personality: 'Curious and thoughtful', expressions: {} }];
  private chats: Chat[] = [{ id: 'demo', persona_id: 'astra', created_at: now() }];
  private messages: Record<string, StoredMessage[]> = {
    demo: [
      stored('demo', 'user', 'How should I structure my assistant?'),
      stored('demo', 'assistant', 'Keep the **core independent** of the transport. Your frontend should only know the client contract.\n\n```python\nclass AssistantClient(Protocol):\n    async def chat(self, request): ...\n```'),
    ],
  };
  private memories: MemoryEntry[] = [{ id: 'm1', persona_id: 'astra', text: 'Prefers local-first, modular architecture.', created_at: now() }];

  async health(): Promise<HealthReport> {
    return { llm_ok: true, database_ok: true, retriever_ok: true, details: {} };
  }
  async diagnostics(): Promise<DiagnosticsReport> {
    return { llm_provider: 'mock', llm_model: 'mock-model', api_key_configured: false, tool_calling: false, structured_output: false, streaming: true, context_window: null, options: { temperature: 0.7, top_p: 1.0, max_tokens: 2048, stop: [], available_expressions: {} }, max_output_tokens: 2048, context_budget_tokens: 8192, reserved_output_tokens: 2048, room_tokens: 6144, history_limit: 20, database_provider: 'mock', retriever: 'mock', rag_top_k: 5, few_shot_examples: true };
  }
  async listChats(): Promise<Chat[]> { return [...this.chats]; }
  async createChat(personaId: string): Promise<Chat> {
    const chat: Chat = { id: crypto.randomUUID(), persona_id: personaId, created_at: now() };
    this.chats.unshift(chat);
    this.messages[chat.id] = [];
    return chat;
  }
  async deleteChat(id: string): Promise<void> { this.chats = this.chats.filter(c => c.id !== id); delete this.messages[id]; }
  async history(id: string): Promise<StoredMessage[]> { return [...(this.messages[id] ?? [])]; }
  async send(id: string, _personaId: string, text: string): Promise<ChatResult> {
    this.messages[id].push(stored(id, 'user', text));
    await new Promise(resolve => setTimeout(resolve, 650));
    const message = stored(id, 'assistant', 'This is a **local preview**. Your message was received successfully.');
    this.messages[id].push(message);
    return { chat_id: id, message, expression: null, tool_events: [{ tool_name: 'mock', ok: true, summary: 'Mock response generated' }], warnings: [] };
  }
  // Replay the streamed turn in memory: one tool event, the reply word by word,
  // then the same closing `done` the backend sends (B6).
  async sendStream(id: string, _personaId: string, text: string, onEvent: (event: ChatStreamEvent) => void): Promise<ChatResult> {
    this.messages[id].push(stored(id, 'user', text));
    const reply = 'This is a **local preview**. Your message was received successfully.';
    await new Promise(resolve => setTimeout(resolve, 250));
    const tool: ToolEvent = { tool_name: 'mock', ok: true, summary: 'Mock response generated' };
    onEvent({ type: 'tool', text: '', tool_event: tool, result: null, error: null });
    for (const word of reply.split(/(?<= )/)) {
      await new Promise(resolve => setTimeout(resolve, 45));
      onEvent({ type: 'delta', text: word, tool_event: null, result: null, error: null });
    }
    const message = stored(id, 'assistant', reply);
    this.messages[id].push(message);
    const result: ChatResult = { chat_id: id, message, expression: null, tool_events: [tool], warnings: [] };
    onEvent({ type: 'done', text: '', tool_event: null, result, error: null });
    return result;
  }
  async listPersonas(): Promise<Persona[]> { return structuredClone(this.personas); }
  async getPersona(id: string): Promise<Persona> {
    const persona = this.personas.find(p => p.id === id);
    if (!persona) throw new Error('Persona not found');
    return structuredClone(persona);
  }
  async savePersona(persona: Persona): Promise<Persona> {
    this.personas = this.personas.filter(p => p.id !== persona.id);
    this.personas.push(structuredClone(persona));
    return persona;
  }
  async deletePersona(id: string): Promise<void> {
    if (this.chats.some(c => c.persona_id === id)) throw new Error('Persona is in use');
    this.personas = this.personas.filter(p => p.id !== id);
  }
  async listMemories(personaId?: string): Promise<MemoryEntry[]> { return this.memories.filter(m => !personaId || m.persona_id === personaId); }
  async remember(text: string, personaId?: string): Promise<MemoryEntry> {
    const entry: MemoryEntry = { id: crypto.randomUUID(), persona_id: personaId ?? null, text, created_at: now() };
    this.memories.push(entry);
    return entry;
  }
  async deleteMemory(id: string): Promise<void> { this.memories = this.memories.filter(m => m.id !== id); }
}
