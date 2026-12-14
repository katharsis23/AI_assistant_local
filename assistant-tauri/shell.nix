# Component-local development shell for the Tauri client.
# Keeps Tauri's GTK/WebKit build and runtime dependencies out of the global
# shell.nix: the Python backend never needs them.
{
  pkgs ? import <nixpkgs> { },
}:

let
  deps = import ./dependencies.nix { inherit pkgs; };
in
pkgs.mkShell {
  packages = deps.build ++ deps.optionalWayland;
  # WebKitGTK/GTK are needed at compile time (pkg-config) and when running the
  # dev binary, so they are both build inputs and on LD_LIBRARY_PATH.
  buildInputs = deps.runtime;
  shellHook = ''
    export LD_LIBRARY_PATH="${
      pkgs.lib.makeLibraryPath (deps.runtime ++ [ pkgs.xz.out ])
    }:''${LD_LIBRARY_PATH:-}"

    # GTK's native file chooser (tauri-plugin-dialog) resolves its GSettings
    # schemas from XDG_DATA_DIRS. NixOS does not install these system-wide, so
    # without this the dialog aborts with:
    #   GLib-GIO-ERROR: Settings schema 'org.gtk.Settings.FileChooser' is not installed
    export XDG_DATA_DIRS="${
      pkgs.lib.makeSearchPath "share" [
        pkgs.gtk3
        pkgs.gsettings-desktop-schemas
      ]
    }:''${XDG_DATA_DIRS:-/run/current-system/sw/share}"

    export WEBKIT_DISABLE_DMABUF_RENDERER=1
    # export WEBKIT_DISABLE_COMPOSITING_MODE=1

    echo "assistant-tauri dev shell: node $(node --version), cargo $(cargo --version)"
  '';
}
