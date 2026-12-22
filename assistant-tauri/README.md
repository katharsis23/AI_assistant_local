# Assistant · Tauri sidebar

Tauri 2 + vanilla TypeScript + HTML/CSS. WebKitGTK 4.1 on Linux. No Chromium runtime. `createClient()` selects the native client inside Tauri and the mock client in a plain browser, so views depend only on the abstract contract (ADR-026). The native client talks to the Python FastAPI service over its Unix socket; the browser preview needs no server. Initial native window 480 × 850 logical pixels, resizable. CSS uses relative units, flex/grid, intrinsic sizes and aspect ratios.

## Run

- `npm install`
- `npm run dev` — browser preview (file picker requires native Tauri).
- `fish ../scripts/dev.fish` — backend and native client together (`--web` for the browser preview).
- `npm run tauri dev` — native preview.
- `npm run build` — typecheck and frontend build.
- `npm run tauri build` — native build, bundling disabled by default.

`dependencies.nix` lists packages only; integrate into your shell.nix and verify names against your nixpkgs revision. npm and Cargo manifests declare language dependencies. Lockfiles are not included because dependencies could not be resolved in the build environment.

## Backend connection

Inside Tauri, `src/tauriClient.ts` calls Rust commands that speak HTTP over the backend's Unix domain socket (ADR-023). `python -m assistant.adapters.fastapi` starts the API; `fish ../scripts/dev.fish` starts it together with the native client. The client resolves the socket like the server: `ASSISTANT_TRANSPORT__SOCKET_PATH` (the backend's `transport.socket_path`) → `ASSISTANT_SOCKET_PATH` (app alias) → `$XDG_RUNTIME_DIR/assistant/api.sock` → `/tmp/assistant-<uid>/api.sock`; the dev script exports both variables. Build the native side from this directory with `nix-shell` (it imports `dependencies.nix`, so GTK/WebKit stay out of the global shell). Errors from the API arrive as `BackendError` carrying the backend's `code` and `message`. Chat turns stream: `sendStream` calls the `chat_stream` command with a Tauri `Channel`, Rust decodes the chunked `POST /chat/stream` response as it arrives and pushes every `delta`/`tool` frame to the WebView, and the closing `done` frame resolves the promise (an `error` frame or a pre-flight `400`/`501` rejects instead). See CONTRACT.md.

## Layer shell

The default native window is an ordinary always-on-top Tauri window, NOT a layer surface. On Wayland the compositor may ignore always-on-top. For true layer shell use a native GTK3 integration with gtk-layer-shell: initialize the GTK window as a layer surface before it is realized, set right/top/bottom anchors, overlay or top layer, exclusive zone 0, and on-demand keyboard interactivity. Tauri's window creation lifecycle must be verified or adapted before implementing this. The optional package alone does not activate layer shell. Alternatively use compositor window rules for a floating sidebar. No fake layer-shell claim.

## Security and integration

The asset protocol is restricted to HOME by default; narrow it to a user-selected persona asset directory for production. Markdown is sanitized, remote images are blocked, and CSP is restrictive. Mock state is in memory except theme preference. Do not expose unrestricted filesystem or shell commands. See CONTRACT.md. Native file selection is supported; browser preview uses the placeholder artwork. The orb is CSS, not an external image.

## Known limitations

The native UDS client is implemented, but no native build or WebKit runtime test was performed here; native layer-shell integration is still left to the application owner. Message mutations are disabled per specification. Theme presets are built in; external themes.json loading is not implemented. Expression mapping uses separate name/path fields with a file picker; description, personality and system prompt open in a viewport-sized editor. Transitions fade in rather than crossfade. Initial dimensions are window defaults only. The frontend is a prototype and does not include automated end-to-end tests.

## Logging

Rust prints one `[transport]` line per UDS exchange (status and duration; a streamed turn adds its event count) to the `tauri dev` terminal; the TypeScript client logs command timings and errors to the WebView console. Neither side logs message text. Backend logging (request ids, LLM, database) is described in the root README.
