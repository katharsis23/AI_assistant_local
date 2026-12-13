# Assistant sidebar — QML frontend

Qt 6.8+ target; validated with Qt 6.11.1 (PySide6) from `nix-shell`. The `qml/` tree is loaded **in place** by `assistant.adapters.qt.app` (`$ASSISTANT_QML_DIR`, default `<repo>/assistant-ui/qml`); nothing is copied. All icons are local, original simplified Lucide-style line drawings (not the official Lucide distribution).

## Preview

From this directory, run `QT_QUICK_CONTROLS_STYLE=Basic qml qml/preview/Preview.qml` (the Qt declarative QML runner may be named `qml6` or located under Qt's bin directory; in the Nix shell it comes from `qt6.qtdeclarative`). Choose History → Architecture discussion, or create a chat. Mock data is in memory only. Ctrl+N opens history, Ctrl+1 opens chat, Ctrl+R refreshes. Enter sends, Shift+Enter inserts a newline.

## Integration

Start the API server first (`python -m assistant.adapters.fastapi`, socket at `$XDG_RUNTIME_DIR/assistant/api.sock`), then run the client from the repo root:

```sh
nix-shell                                              # PySide6 6.11.1 + qasync, sets QT_QUICK_CONTROLS_STYLE
PYTHONPATH=src python -m assistant.adapters.qt.app      # side-panel window
```

Headless smoke check without a display: `QT_QPA_PLATFORM=offscreen PYTHONPATH=src python -m assistant.adapters.qt.app`. The entry point registers `backend` as a context property before loading `AppShell.qml`, sets the Basic controls style before the engine exists, and owns the window lifecycle (QT_CLIENT.md §7). Qt must come from one provider only — uninstall pip `PySide6`/`shiboken6`/`qasync` wheels before using the Nix shell, and never mix pip Qt binaries with Nix Qt plugins. See BRIDGE.md for the slot/signal contract.

## Layer shell

`AppShell.qml` is an ordinary window for preview. Production must initialize a compatible LayerShellQt integration before showing the window, using the native host (or a binding exposing LayerShellQt). Configure right/top/bottom anchors, overlay layer, exclusive zone 0, on-demand keyboard interaction and logical width 480 or available width, whichever is smaller. Do not set an exclusive zone unless you want to reserve desktop space. A standard PySide6 installation does not expose KDE LayerShellQt C++ APIs. Installing the package alone does not guarantee integration. A native host/binding and compositor test remain necessary. Avoid treating always-on-top as equivalent. On Wayland global positioning is compositor-controlled.

## Layout and limitations

480 is only the initial logical width. Internal dimensions derive from font metrics, implicit sizes, layouts and parent proportions. Themes Mocha, Midnight, Latte are built in; the selection persists through `QtCore.Settings` (`app.py` sets the organization/application names, `AppShell.qml` stores `activeTheme`). External `themes.json` loading is still left to the host; this is a deviation from the specification. Character image fades in on load, not a true two-image crossfade. Markdown uses native Qt rendering; fenced code parsing is deliberately simple, not a complete Markdown parser. Message operations are disabled pending backend routes.

The DTO mapping is now checked against `assistant.api`: a `Chat` has no `title` (the list shows a placeholder plus the persona name), `StoredMessage` nests its text under `message` (`Backend.toBubbles` flattens it) and `MemoryEntry.text` is what the memory panel renders. Still missing: error correlation and operation-level error reporting (the single `errorOccurred` signal carries only `code`/`message`, so a failed turn reloads history instead of retrying), and a subtle health state (health is one connected flag). Overlapping history/memory requests are not deduplicated.

The client is runtime-tested headless (`QT_QPA_PLATFORM=offscreen`) against a live UDS server, including the quit path; the bridge and client have unit tests. Interactive validation on a Wayland session and the LayerShellQt host remain to be done.
