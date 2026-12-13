# Development shell: Python 3.13 plus the Qt runtime from *this* nixpkgs.
#
# PySide6 and the Qt QML modules must come from one nixpkgs revision. The pip
# wheel bundles its own plugins and fails to import on NixOS (`libstdc++.so.6`,
# then the xcb/GL libraries), and mixing it with Nix Qt plugins breaks QML
# loading. The inventory shared with the QML prototype lives in
# `assistant-ui/dependencies.nix`, so the shell and the preview agree.
#
# When the `<nixpkgs>` channel is not installed, run
# `nix-shell -I nixpkgs=flake:nixpkgs` to use the pinned flake registry entry.
{
  pkgs ? import <nixpkgs> { },
}:

let
  ui = import ./assistant-ui/dependencies.nix { inherit pkgs; };

  # Qt first (PySide6, qasync), then what the tests, linters and the FastAPI
  # adapter import at runtime.
  pythonPackages =
    ps:
    ui.python ps
    ++ (with ps; [
      fastapi
      mypy
      pydantic
      pydantic-settings
      pytest
      pytest-asyncio
      ruff
      uvicorn
    ]);

  python = pkgs.python313.withPackages pythonPackages;
in
pkgs.mkShell {
  packages = [
    python
    pkgs.poetry
    pkgs.git
    pkgs.pre-commit
  ]
  # Qt tools (`qml`, `qmllint`) for the standalone QML preview. The layer-shell
  # package is deliberately absent: it is an experiment without a Python binding.
  ++ ui.runtime
  ++ ui.optional
  ++ ui.development;

  env = {
    # QQmlApplicationEngine must not require a desktop style plugin.
    QT_QUICK_CONTROLS_STYLE = "Basic";
  };

  shellHook = ''
    qt="$(python -c 'import PySide6; print(PySide6.__version__)' 2>/dev/null || echo unavailable)"
    echo "Python $(python --version 2>&1 | cut -d' ' -f2) with PySide6 $qt"
    echo "Launch the client with: python -m assistant.adapters.qt.app"
  '';
}
