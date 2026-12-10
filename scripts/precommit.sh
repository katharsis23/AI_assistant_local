#!/usr/bin/env bash
# Run a Python tool for the pre-commit hooks without assuming an active shell.
#
# Hooks run in a plain non-interactive shell where `poetry` is not on PATH (it
# comes from `shell.nix`). Resolution order, cheapest first:
#
#   1. the in-project virtualenv (poetry.toml: virtualenvs.in-project = true);
#   2. `poetry run` when Poetry is already on PATH (inside `nix-shell`);
#   3. `nix-shell --run "poetry run ..."` as a last resort (slow, but works
#      from any shell once the environment is built).
#
# Usage: scripts/precommit.sh <tool> [args...]   e.g. scripts/precommit.sh ruff check src tests
set -euo pipefail

if [ "$#" -eq 0 ]; then
    echo "usage: $0 <command> [args...]" >&2
    exit 2
fi

tool="$1"
shift

if [ -x ".venv/bin/${tool}" ]; then
    exec ".venv/bin/${tool}" "$@"
fi

if command -v poetry >/dev/null 2>&1; then
    exec poetry run "${tool}" "$@"
fi

if command -v nix-shell >/dev/null 2>&1; then
    printf -v quoted '%q ' "${tool}" "$@"
    exec nix-shell --run "poetry run ${quoted}"
fi

echo "error: cannot run '${tool}': no .venv/bin/${tool}, poetry or nix-shell found." >&2
echo "hint: enter the environment with 'nix-shell --run \"poetry install\"' once." >&2
exit 1
