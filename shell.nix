{ pkgs ? import <nixpkgs> {} }:

pkgs.mkShell {
  packages = with pkgs; [
    python313
    poetry
    git
    pre-commit
  ];
  # Add Qt and GPU runtime dependencies after the architecture is settled.
}
