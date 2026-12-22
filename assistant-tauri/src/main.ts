import './style.css';
import { marked } from 'marked';
import DOMPurify from 'dompurify';
import hljs from 'highlight.js';
import { convertFileSrc, isTauri } from '@tauri-apps/api/core';
import { open } from '@tauri-apps/plugin-dialog';
import {
  blankPersona,
  type AssistantClient,
  type Chat,
  type MemoryEntry,
  type Persona,
  type StoredMessage,
  type ToolEvent,
} from './client';
import { createClient } from './clientFactory';
import icon0 from 'lucide-static/icons/sparkles.svg?raw';
import icon1 from 'lucide-static/icons/message-circle.svg?raw';
import icon2 from 'lucide-static/icons/history.svg?raw';
import icon3 from 'lucide-static/icons/users.svg?raw';
import icon4 from 'lucide-static/icons/brain.svg?raw';
import icon5 from 'lucide-static/icons/settings.svg?raw';
import icon6 from 'lucide-static/icons/x.svg?raw';
import icon7 from 'lucide-static/icons/chevron-down.svg?raw';
import icon8 from 'lucide-static/icons/chevron-up.svg?raw';
import icon9 from 'lucide-static/icons/plus.svg?raw';
import icon10 from 'lucide-static/icons/circle-check.svg?raw';
import icon11 from 'lucide-static/icons/copy.svg?raw';
import icon12 from 'lucide-static/icons/pencil.svg?raw';
import icon13 from 'lucide-static/icons/refresh-cw.svg?raw';
import icon14 from 'lucide-static/icons/git-branch.svg?raw';
import icon15 from 'lucide-static/icons/trash-2.svg?raw';
import icon16 from 'lucide-static/icons/arrow-up.svg?raw';
import icon17 from 'lucide-static/icons/image.svg?raw';
import icon18 from 'lucide-static/icons/maximize-2.svg?raw';

type ViewMessage = StoredMessage & { tool_events?: ToolEvent[]; warnings?: string[] };
type Page = 'chat' | 'history' | 'personas' | 'memory' | 'settings';
type PersonaTextField = 'description' | 'personality' | 'system_prompt';

interface ExpressionRow {
  name: string;
  path: string;
}

const icons: Record<string, string> = {
  sparkles: icon0,
  'message-circle': icon1,
  history: icon2,
  users: icon3,
  brain: icon4,
  settings: icon5,
  x: icon6,
  'chevron-down': icon7,
  'chevron-up': icon8,
  plus: icon9,
  'check-circle': icon10,
  copy: icon11,
  pencil: icon12,
  'refresh-cw': icon13,
  'git-branch': icon14,
  'trash-2': icon15,
  'arrow-up': icon16,
  image: icon17,
  'maximize-2': icon18,
};

const icon = (name: string): string => icons[name] ?? '';
const esc = (value: unknown): string =>
  String(value ?? '').replace(
    /[&<>"']/g,
    (character) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[character]!,
  );
const md = (text: string): string =>
  DOMPurify.sanitize(marked.parse(text, { async: false }) as string, {
    FORBID_TAGS: ['img', 'style', 'form'],
    FORBID_ATTR: ['style', 'id', 'name'],
  });

const client: AssistantClient = createClient();
const app = document.querySelector<HTMLDivElement>('#app')!;

let page: Page = 'chat';
let chats: Chat[] = [];
let personas: Persona[] = [];
let messages: ViewMessage[] = [];
let memories: MemoryEntry[] = [];
let active = '';
let busy = false;
// The turn currently streaming (B6): text and tool events accumulate here until
// the closing `done` refreshes the persisted history.
let streamChat = '';
let streamText = '';
let streamTools: ToolEvent[] = [];
let frame = 0;
let collapsed = false;
let expression = '';
let error = '';
let draft = '';
let editing: Persona | null = null;
let filter = '';
let theme = localStorage.getItem('theme') || 'mocha';
let expressionRows: ExpressionRow[] = [];

const nav: Array<[Page, string, string]> = [
  ['chat', 'message-circle', 'Chat'],
  ['history', 'history', 'History'],
  ['personas', 'users', 'Personas'],
  ['memory', 'brain', 'Memory'],
  ['settings', 'settings', 'Settings'],
];

// Description, personality and system prompt are long-form fields: each gets
// an expand button that opens the large editor below.
const LONG_FIELDS: PersonaTextField[] = ['description', 'personality', 'system_prompt'];

const btn = (action: string, iconName: string, label: string, extra = ''): string =>
  `<button data-action="${action}" title="${esc(label)}" aria-label="${esc(label)}" ${extra}>${icon(iconName)}<span>${esc(label)}</span></button>`;
const toolLine = (event: ToolEvent): string =>
  `${esc(event.tool_name)}${event.summary ? ` · ${esc(event.summary)}` : ''}`;
const current = (): Chat | undefined => chats.find((chat) => chat.id === active);
const persona = (): Persona | undefined => personas.find((item) => item.id === current()?.persona_id);
const chatLabel = (chat?: Chat): string =>
  chat ? new Date(chat.created_at).toLocaleString() : 'No conversation';
const fieldLabel = (key: string): string => key.replaceAll('_', ' ');

function imageUrl(path: string): string {
  return isTauri() && path.startsWith('/') ? convertFileSrc(path) : '';
}

function renderHeader(): string {
  return `<header class="top"><div class="brand">${icon('sparkles')}</div><div><strong>assistant<span class="dot">.</span></strong><small>PERSONAL INTELLIGENCE</small></div><span class="status"><i></i> ${isTauri() ? 'LIVE' : 'PREVIEW'}</span></header><nav>${nav
    .map(([id, iconName, title]) => btn('nav:' + id, iconName, title, `class="${page === id ? 'selected' : ''}"`))
    .join('')}</nav>`;
}

function renderChat(activePersona: Persona | undefined): string {
  const image = imageUrl(expression || activePersona?.expressions[activePersona.default_expression] || '');
  const portrait = image
    ? `<img src="${esc(image)}" alt="Character expression">`
    : `<div class="orb"></div><div class="orbit"></div><div class="star">${icon('sparkles')}</div>`;
  const history = messages
    .map((message, index) => {
      const label = message.message.role === 'user' ? 'YOU' : esc(activePersona?.name || 'ASSISTANT');
      const tools = (message.tool_events || [])
        .map((event) => `<div class="tool">${icon('check-circle')} ${toolLine(event)}</div>`)
        .join('');
      const warnings = (message.warnings || []).map((warning) => `<div class="error">${esc(warning)}</div>`).join('');
      const actions =
        btn('copy:' + index, 'copy', 'Copy', 'class="icon-only"') +
        (message.message.role === 'user'
          ? btn('', 'pencil', 'Edit (not available)', 'disabled class="icon-only"')
          : btn('', 'refresh-cw', 'Regenerate (not available)', 'disabled class="icon-only"')) +
        btn('', 'git-branch', 'Branch (not available)', 'disabled class="icon-only"') +
        btn('', 'trash-2', 'Delete (not available)', 'disabled class="icon-only"');
      return `<article class="message ${message.message.role}"><small>${label}</small><div class="bubble markdown">${md(message.message.content)}${tools}${warnings}</div><div class="actions">${actions}</div></article>`;
    })
    .join('');
  // The reply is rendered from the deltas while it streams; the closing `done`
  // replaces it with the persisted history.
  const streaming = streamChat === active && (streamText !== '' || streamTools.length > 0);
  const pending = streaming
    ? `<article class="message assistant"><small>${esc(activePersona?.name || 'ASSISTANT')}</small><div class="bubble markdown">${md(streamText)}${streamTools.map((event) => `<div class="tool">${icon('check-circle')} ${toolLine(event)}</div>`).join('')}</div></article>`
    : '';
  return `<section class="hero ${collapsed ? 'compact' : ''}"><div class="art">${portrait}</div><div class="hero-copy"><small>YOUR COMPANION</small><h1>${esc(activePersona?.name || 'Assistant')}<span class="dot">.</span></h1><p>${esc(activePersona?.description || 'Start a conversation')}</p></div>${btn('collapse', collapsed ? 'chevron-down' : 'chevron-up', 'Toggle portrait', 'class="collapse icon-only"')}</section><div class="sectionline"><span>${esc(chatLabel(current()))}</span>${btn('nav:history', 'plus', 'New chat', 'class="icon-only"')}</div><div class="messages" aria-live="polite">${history}${pending}${busy && !streaming ? '<p class="thinking">Thinking<span>…</span></p>' : ''}</div><form id="composer"><textarea name="message" placeholder="Message your companion…" ${busy || !active ? 'disabled' : ''}>${esc(draft)}</textarea><div class="composebar"><small>LOCAL SESSION · MARKDOWN</small><button class="primary icon-only" aria-label="Send" ${busy || !active ? 'disabled' : ''}>${icon('arrow-up')}</button></div></form>`;
}

function renderHistory(): string {
  const options = personas
    .map((item) => `<option value="${esc(item.id)}">${esc(item.name)}</option>`)
    .join('');
  const entries = chats
    .map((chat) => {
      const owner = personas.find((item) => item.id === chat.persona_id)?.name;
      return `<div class="entry"><button data-action="chat:${esc(chat.id)}"><strong>${esc(chatLabel(chat))}</strong><small>${esc(owner)}</small></button>${btn('deletechat:' + esc(chat.id), 'trash-2', 'Delete', 'class="icon-only"')}</div>`;
    })
    .join('');
  return `<section class="panel"><h2>Conversations</h2><form id="newchat"><select name="persona" required>${options}</select><button class="primary" ${personas.length ? '' : 'disabled'}>New chat</button></form>${entries || '<p>No conversations yet.</p>'}</section>`;
}

function renderPersonas(): string {
  if (!editing) {
    const entries = personas
      .map(
        (item) =>
          `<div class="entry"><button data-action="edit:${esc(item.id)}"><strong>${esc(item.name)}</strong><small>${esc(item.description)}</small></button>${btn('deletepersona:' + esc(item.id), 'trash-2', 'Delete', 'class="icon-only"')}</div>`,
      )
      .join('');
    return `<section class="panel"><h2>Personas</h2>${btn('newpersona', 'plus', 'New persona', 'class="primary"')}${entries}</section>`;
  }

  const draftPersona = editing;
  const expressionNames = expressionRows
    .map((row) => row.name.trim())
    .filter((name) => name.length > 0);
  const longFields = LONG_FIELDS.map(
    (key) => `<label class="long-field">${esc(fieldLabel(key))}<button type="button" data-action="expand:${key}" class="icon-only field-expand" title="Open the large editor">${icon('maximize-2')}</button><textarea name="${key}">${esc(draftPersona[key])}</textarea></label>`,
  ).join('');
  const expressionEditor = expressionRows
    .map(
      (row, index) => `<div class="expression-row"><label>Name<input data-expression-name value="${esc(row.name)}" placeholder="neutral" /></label><label>Image path<input data-expression-path value="${esc(row.path)}" placeholder="/home/you/pictures/neutral.png" /></label><button type="button" data-action="pick:${index}" class="icon-only" title="Choose an image for ${esc(row.name || 'this expression')}">${icon('image')}</button><button type="button" data-action="removeexpr:${index}" class="icon-only" title="Remove this expression">${icon('trash-2')}</button></div>`,
    )
    .join('');

  return `<section class="panel"><h2>Personas</h2><form id="personaform"><label>Name<input name="name" value="${esc(draftPersona.name)}" required /></label>${longFields}<label>Default expression<input name="default_expression" list="expression-names" value="${esc(draftPersona.default_expression)}" placeholder="neutral" /></label><datalist id="expression-names">${expressionNames.map((name) => `<option value="${esc(name)}"></option>`).join('')}</datalist><fieldset class="expressions"><legend>Expressions</legend><p>Map a name the model may choose to an image file. Keep the path absolute; the image button fills it in.</p>${expressionEditor}${btn('addexpr', 'plus', 'Add expression', 'type="button"')}</fieldset><div class="form-actions"><button class="primary">Save persona</button>${btn('cancel', 'x', 'Cancel', 'type="button"')}</div></form></section>`;
}

function renderMemory(): string {
  const options = personas
    .map(
      (item) =>
        `<option value="${esc(item.id)}" ${filter === item.id ? 'selected' : ''}>${esc(item.name)}</option>`,
    )
    .join('');
  const entries = memories
    .map(
      (entry) =>
        `<div class="entry"><p>${esc(entry.text)}</p>${btn('deletememory:' + esc(entry.id), 'trash-2', 'Delete', 'class="icon-only"')}</div>`,
    )
    .join('');
  return `<section class="panel"><h2>Memory</h2><select id="filter"><option value="">All personas</option>${options}</select>${entries || '<p>No memories.</p>'}</section>`;
}

function renderSettings(): string {
  const themes = ['mocha', 'midnight', 'latte']
    .map(
      (name) =>
        `<button data-action="theme:${name}" class="swatch ${name} ${theme === name ? 'selected' : ''}"><i></i><strong>${name}</strong></button>`,
    )
    .join('');
  return `<section class="panel"><h2>Appearance</h2><p>Choose your atmosphere.</p><div class="themes">${themes}</div><h2>Connection</h2><div class="entry">${isTauri() ? 'Tauri client · Unix socket' : 'Mock client · No server connected'}</div><p>Ctrl+1 Chat · Ctrl+N New chat · Ctrl+R Refresh</p></section>`;
}

function render(): void {
  document.documentElement.dataset.theme = theme;
  const activePersona = persona();
  let content: string;
  if (page === 'chat') content = renderChat(activePersona);
  else if (page === 'history') content = renderHistory();
  else if (page === 'personas') content = renderPersonas();
  else if (page === 'memory') content = renderMemory();
  else content = renderSettings();
  const banner = error ? `<aside class="error">${esc(error)} ${btn('dismiss', 'x', 'Dismiss')}</aside>` : '';
  app.innerHTML = `${renderHeader()}${banner}<main>${content}</main><footer><span><i></i> ${isTauri() ? 'UDS TRANSPORT' : 'MOCK TRANSPORT'}</span><span>PRIVATE BY DESIGN</span></footer>`;
  app.querySelectorAll<HTMLElement>('pre code').forEach((element) => {
    hljs.highlightElement(element);
    const button = document.createElement('button');
    button.textContent = 'Copy code';
    button.className = 'codecopy';
    button.onclick = () => void copy(element.textContent || '');
    element.parentElement!.prepend(button);
  });
  const list = app.querySelector<HTMLElement>('.messages');
  if (list) list.scrollTop = list.scrollHeight;
}

// A streamed turn delivers many deltas per second; one render per animation
// frame keeps the Markdown pass cheap without visibly delaying the text.
function scheduleRender(): void {
  if (frame) return;
  frame = requestAnimationFrame(() => {
    frame = 0;
    render();
  });
}

function startPersona(source: Persona): void {
  editing = structuredClone(source);
  expressionRows = Object.entries(source.expressions).map(([name, path]) => ({ name, path }));
  if (expressionRows.length === 0) {
    expressionRows = [{ name: source.default_expression || 'neutral', path: '' }];
  }
}

function readExpressionRows(form: HTMLFormElement): ExpressionRow[] {
  const names = [...form.querySelectorAll<HTMLInputElement>('[data-expression-name]')];
  const paths = [...form.querySelectorAll<HTMLInputElement>('[data-expression-path]')];
  return names.map((input, index) => ({ name: input.value, path: paths[index]?.value ?? '' }));
}

function readPersonaForm(): Persona | null {
  if (!editing) return null;
  const form = app.querySelector<HTMLFormElement>('#personaform');
  if (!form) return null;
  const data = new FormData(form);
  const updated: Persona = {
    ...editing,
    name: String(data.get('name') ?? ''),
    description: String(data.get('description') ?? ''),
    personality: String(data.get('personality') ?? ''),
    system_prompt: String(data.get('system_prompt') ?? ''),
    default_expression: String(data.get('default_expression') ?? ''),
    expressions: {},
  };
  for (const row of readExpressionRows(form)) {
    const name = row.name.trim();
    if (name) updated.expressions[name] = row.path.trim();
  }
  if (!updated.default_expression.trim()) {
    updated.default_expression = Object.keys(updated.expressions)[0] ?? 'neutral';
  }
  return updated;
}

function syncPersonaForm(): void {
  if (!editing) return;
  const form = app.querySelector<HTMLFormElement>('#personaform');
  if (!form) return;
  expressionRows = readExpressionRows(form);
  editing = readPersonaForm();
}

function openTextEditor(key: PersonaTextField): void {
  const form = app.querySelector<HTMLFormElement>('#personaform');
  const source = form?.querySelector<HTMLTextAreaElement>(`[name="${key}"]`);
  if (!source) return;
  const backdrop = document.createElement('div');
  backdrop.className = 'modal-backdrop';
  backdrop.innerHTML = `<div class="modal" role="dialog" aria-modal="true" aria-label="${esc(fieldLabel(key))}"><header><strong>${esc(fieldLabel(key))}</strong><button type="button" class="icon-only" data-modal="close" title="Close">${icon('x')}</button></header><textarea class="modal-editor" spellcheck="true"></textarea><footer><small>Long-form editor · Esc or Done saves</small><button type="button" class="primary" data-modal="done">Done</button></footer></div>`;
  const editor = backdrop.querySelector<HTMLTextAreaElement>('.modal-editor')!;
  editor.value = source.value;
  const close = (): void => {
    source.value = editor.value;
    if (editing) editing[key] = editor.value;
    document.removeEventListener('keydown', onKey);
    backdrop.remove();
    source.focus();
  };
  const onKey = (event: KeyboardEvent): void => {
    if (event.key === 'Escape' || (event.key === 'Enter' && (event.ctrlKey || event.metaKey))) {
      event.preventDefault();
      close();
    }
  };
  backdrop.addEventListener('click', (event) => {
    if ((event.target as HTMLElement).closest('[data-modal]')) close();
  });
  document.addEventListener('keydown', onKey);
  document.body.append(backdrop);
  editor.focus();
  editor.setSelectionRange(editor.value.length, editor.value.length);
}

async function chooseImage(): Promise<string | null> {
  if (!isTauri()) {
    syncPersonaForm();
    error = 'The image picker is available in the desktop app; paste an absolute path instead.';
    render();
    return null;
  }
  try {
    const selected = await open({
      multiple: false,
      directory: false,
      filters: [{ name: 'Images', extensions: ['png', 'jpg', 'jpeg', 'webp', 'gif'] }],
    });
    if (Array.isArray(selected)) return selected[0] ?? null;
    return selected ?? null;
  } catch (cause) {
    console.error('[client] image picker failed', cause);
    syncPersonaForm();
    error = `The image picker failed: ${String(cause)}`;
    render();
    return null;
  }
}

async function pickExpressionImage(index: number): Promise<void> {
  const selected = await chooseImage();
  if (selected === null) return;
  const input = app.querySelector<HTMLInputElement>(`[data-expression-path="${index}"]`);
  if (input) input.value = selected;
  const form = app.querySelector<HTMLFormElement>('#personaform');
  if (form) expressionRows = readExpressionRows(form);
}

async function refresh(): Promise<void> {
  [chats, personas, memories] = await Promise.all([
    client.listChats(),
    client.listPersonas(),
    client.listMemories(filter || undefined),
  ]);
  if (!chats.some((chat) => chat.id === active)) {
    active = chats[0]?.id ?? '';
    expression = '';
  }
  messages = active ? await client.history(active) : [];
  render();
}

async function run(action: () => Promise<void>): Promise<void> {
  try {
    error = '';
    await action();
  } catch (cause) {
    // Keep a half-filled persona form when an action fails.
    syncPersonaForm();
    error = String(cause);
    render();
  }
}

async function copy(text: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const field = document.createElement('textarea');
    field.value = text;
    document.body.append(field);
    field.select();
    document.execCommand('copy');
    field.remove();
  }
}

app.addEventListener('input', (event) => {
  const target = event.target as HTMLTextAreaElement;
  if (target.name === 'message') draft = target.value;
});

app.addEventListener('change', (event) => {
  if ((event.target as HTMLElement).id === 'filter') {
    filter = (event.target as HTMLSelectElement).value;
    void run(refresh);
  }
});

app.addEventListener('click', (event) => {
  const button = (event.target as HTMLElement).closest<HTMLButtonElement>('button[data-action]');
  if (!button || button.disabled) return;
  event.preventDefault();
  const [action, ...rest] = (button.dataset.action ?? '').split(':');
  const id = rest.join(':');
  void run(async () => {
    if (action === 'nav') {
      page = id as Page;
      editing = null;
      expressionRows = [];
    } else if (action === 'collapse') {
      collapsed = !collapsed;
    } else if (action === 'dismiss') {
      error = '';
    } else if (action === 'theme') {
      theme = id;
      localStorage.setItem('theme', id);
    } else if (action === 'chat') {
      if (busy) return;
      active = id;
      expression = '';
      draft = '';
      page = 'chat';
      await refresh();
      return;
    } else if (action === 'copy') {
      await copy(messages[Number(id)].message.content);
      return;
    } else if (action === 'deletechat') {
      if (busy) return;
      if (confirm('Delete conversation?')) await client.deleteChat(id);
      await refresh();
      return;
    } else if (action === 'newpersona') {
      startPersona(blankPersona());
    } else if (action === 'edit') {
      const found = personas.find((item) => item.id === id);
      if (found) startPersona(found);
    } else if (action === 'cancel') {
      editing = null;
      expressionRows = [];
    } else if (action === 'deletepersona') {
      if (confirm('Delete persona?')) await client.deletePersona(id);
      await refresh();
      return;
    } else if (action === 'deletememory') {
      if (confirm('Delete memory?')) await client.deleteMemory(id);
      await refresh();
      return;
    } else if (action === 'addexpr') {
      syncPersonaForm();
      expressionRows.push({ name: '', path: '' });
    } else if (action === 'removeexpr') {
      syncPersonaForm();
      expressionRows.splice(Number(id), 1);
      if (expressionRows.length === 0) expressionRows.push({ name: '', path: '' });
    } else if (action === 'pick') {
      await pickExpressionImage(Number(id));
      return;
    } else if (action === 'expand') {
      if (LONG_FIELDS.includes(id as PersonaTextField)) openTextEditor(id as PersonaTextField);
      return;
    }
    render();
  });
});

app.addEventListener('submit', (event) => {
  event.preventDefault();
  const form = event.target as HTMLFormElement;
  const data = new FormData(form);
  void run(async () => {
    if (form.id === 'composer') {
      if (busy || !active || !draft.trim()) return;
      const chat = current();
      if (!chat) return;
      const text = draft.trim();
      const chatId = chat.id;
      const personaId = chat.persona_id;
      draft = '';
      busy = true;
      streamChat = chatId;
      streamText = '';
      streamTools = [];
      messages.push({
        id: 'pending',
        chat_id: chatId,
        message: { role: 'user', content: text, tool_calls: [], tool_call_id: null },
        created_at: new Date().toISOString(),
      });
      render();
      try {
        const turn = await client.sendStream(chatId, personaId, text, (event) => {
          if (event.type === 'delta') {
            streamText += event.text;
            scheduleRender();
          } else if (event.type === 'tool' && event.tool_event) {
            streamTools.push(event.tool_event);
            scheduleRender();
          }
        });
        if (active === chatId) {
          expression = turn.expression?.image_ref || expression;
          messages = (await client.history(chatId)).map((stored) =>
            stored.id === turn.message.id
              ? { ...stored, tool_events: turn.tool_events, warnings: turn.warnings }
              : stored,
          );
        }
      } finally {
        busy = false;
        streamChat = '';
        streamText = '';
        streamTools = [];
        render();
      }
    } else if (form.id === 'newchat') {
      if (busy) return;
      active = (await client.createChat(String(data.get('persona')))).id;
      expression = '';
      draft = '';
      page = 'chat';
      await refresh();
    } else if (form.id === 'personaform') {
      const updated = readPersonaForm();
      if (!updated) return;
      await client.savePersona(updated);
      editing = null;
      expressionRows = [];
      await refresh();
    }
  });
});

document.addEventListener('keydown', (event) => {
  const target = event.target as HTMLElement;
  if (event.key === 'Enter' && !event.shiftKey && target.matches('[name=message]')) {
    event.preventDefault();
    app.querySelector<HTMLFormElement>('#composer')?.requestSubmit();
    return;
  }
  if (event.ctrlKey && ['1', 'n', 'r'].includes(event.key.toLowerCase())) {
    event.preventDefault();
    if (event.key === '1') page = 'chat';
    else if (event.key.toLowerCase() === 'n') page = 'history';
    else {
      void run(refresh);
      return;
    }
    render();
  }
});

void run(refresh);
