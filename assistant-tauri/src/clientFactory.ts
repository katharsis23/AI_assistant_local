// Pick the realisation at runtime: native client inside Tauri, mock in a plain
// browser dev server. Views only ever see the abstract ``AssistantClient``.
import { isTauri } from '@tauri-apps/api/core';
import type { AssistantClient } from './client';
import { MockClient } from './mockClient';
import { TauriClient } from './tauriClient';

export function createClient(): AssistantClient {
  return isTauri() ? new TauriClient() : new MockClient();
}
