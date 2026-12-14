#!/usr/bin/env fish
# Start the FastAPI backend and the Tauri client together (development launcher).
#
# Usage:
#   fish scripts/dev.fish [--web] [--socket PATH] [--no-install] [--api-only]
#
#   --web         run the browser preview (`npm run dev`) instead of the native
#                 Tauri window (`npm run tauri dev`).
#   --socket PATH use PATH for the API socket instead of config.json/defaults.
#   --no-install  fail instead of running `npm install` when node_modules is
#                 missing.
#   --api-only    start only the backend and keep it in the foreground.
#
# The socket is resolved with the backend's own settings loader and exported as
# both ASSISTANT_TRANSPORT__SOCKET_PATH (read by the server) and
# ASSISTANT_SOCKET_PATH (read by the Rust client), so the two processes cannot
# disagree. The backend log is mirrored into this terminal (request ids, LLM and
# database tags; ASSISTANT_LOG_LEVEL=DEBUG for more detail). The backend is
# stopped when the client exits or the script is interrupted. The shebang lets it
# run from fish, bash or a keybinding without changing the calling shell.

argparse h/help web 'socket=' no-install api-only -- $argv
or exit 2

if set -q _flag_help
    printf '%s\n' \
        'usage: fish scripts/dev.fish [--web] [--socket PATH] [--no-install] [--api-only]' \
        '' \
        '  --web         browser preview instead of the native Tauri window' \
        '  --socket PATH socket for the API (overrides config.json and defaults)' \
        '  --no-install  do not run npm install when node_modules is missing' \
        '  --api-only    start only the backend and keep it in the foreground'
    exit 0
end

set -l script_dir (realpath (dirname (status --current-filename)))
set -l root (realpath $script_dir/..)
set -l client_dir $root/assistant-tauri

cd $root; or exit 1

# The backend log lands in /tmp; keep new files private to this user.
umask 077

# The in-project virtualenv is the documented environment (poetry install); the
# backend must be a direct child so it can be stopped reliably.
set -g python_cmd $root/.venv/bin/python
if set -q ASSISTANT_PYTHON; and test -n "$ASSISTANT_PYTHON"
    set -g python_cmd $ASSISTANT_PYTHON
else if not test -x $python_cmd
    echo "error: $python_cmd is missing; run 'poetry install' in $root first." >&2
    exit 1
end

# Resolve the socket exactly like the server (config.json + ASSISTANT_* env).
set -l socket
if set -q _flag_socket; and test -n "$_flag_socket"
    set socket (string replace -r '^~/?' $HOME/ -- $_flag_socket)
else
    set -l resolved (env PYTHONPATH=$root/src $python_cmd -c 'from assistant.adapters.fastapi import resolve_socket_path
from assistant.config.settings import load_settings
print(resolve_socket_path(load_settings().transport))' 2>/dev/null)
    if test -n "$resolved"
        set socket $resolved[1]
    end
end
if test -z "$socket"
    if set -q XDG_RUNTIME_DIR; and test -n "$XDG_RUNTIME_DIR"
        set socket $XDG_RUNTIME_DIR/assistant/api.sock
    else
        set socket /tmp/assistant-(id -u)/api.sock
    end
end

# The client runs from assistant-tauri/, so a relative path would resolve
# against the wrong directory: export an absolute socket for both processes.
set socket (realpath -m -- $socket)

set -gx ASSISTANT_TRANSPORT__SOCKET_PATH $socket
set -gx ASSISTANT_SOCKET_PATH $socket

# Set to the backend pid while this script owns a server; empty otherwise.
set -g backend_pid
# PID of the log follower that mirrors the backend log into this terminal.
set -g log_pid

function __assistant_healthy --description 'Probe GET /health over the API socket'
    $python_cmd -c 'import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(1.0)
try:
    s.connect(sys.argv[1])
    s.sendall(b"GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
    head = s.recv(128)
except OSError:
    sys.exit(1)
sys.exit(0 if b" 200 " in head else 1)' $argv[1] 2>/dev/null
end

function __assistant_stop_log_tail --description 'Stop mirroring the backend log'
    if set -q log_pid; and test -n "$log_pid"
        kill $log_pid 2>/dev/null
        set -g log_pid
    end
end

function __assistant_stream_log --description 'Mirror the backend log into this terminal'
    # One process, so stopping it leaves no orphaned pipeline behind. Every
    # backend line already carries its tag (assistant.server, assistant.llm, ...).
    tail -n +1 -F $argv[1] 2>/dev/null &
    set -g log_pid $last_pid
end

function __assistant_stop_backend_now --description 'Stop the backend this script started'
    __assistant_stop_log_tail
    if test -n "$backend_pid"
        kill $backend_pid 2>/dev/null
        for i in (seq 25)
            kill -0 $backend_pid 2>/dev/null; or break
            sleep 0.1
        end
        kill -9 $backend_pid 2>/dev/null
        set -g backend_pid
    end
end

function __assistant_stop_backend --on-signal INT --on-signal TERM --on-signal HUP
    __assistant_stop_backend_now
    exit 130
end

if __assistant_healthy $socket
    echo "→ using the API already listening on $socket"
else
    set -l backend_log /tmp/assistant-dev-backend-(id -u).log
    echo "→ starting the API on $socket (log: $backend_log)"
    env PYTHONPATH=$root/src $python_cmd -m assistant.adapters.fastapi >$backend_log 2>&1 &
    set -g backend_pid $last_pid
    # The backend owns the real log file; mirror it so API requests, LLM calls
    # and database operations are visible next to the client output.
    __assistant_stream_log $backend_log

    set -l attempt 0
    while true
        if __assistant_healthy $socket
            break
        end
        if not kill -0 $backend_pid 2>/dev/null
            echo "error: the API exited during startup; last log lines:" >&2
            __assistant_stop_log_tail
            tail -n 20 $backend_log >&2
            exit 1
        end
        set attempt (math $attempt + 1)
        if test $attempt -ge 100
            echo "error: timed out waiting for $socket; last log lines:" >&2
            __assistant_stop_log_tail
            tail -n 20 $backend_log >&2
            kill $backend_pid 2>/dev/null
            exit 1
        end
        sleep 0.3
    end
    echo "→ API ready"
end

set -l client_status 0
if set -q _flag_api_only
    if test -n "$backend_pid"
        echo "→ API is ready on $socket; press Ctrl-C to stop."
        # Poll instead of ``wait``: fish can spin on a background child while
        # an --on-signal handler is installed, and sleeping between checks lets
        # the TERM/INT handler run promptly.
        while kill -0 $backend_pid 2>/dev/null
            sleep 0.2
        end
        set client_status 0
    else
        echo "→ the API already runs on $socket; nothing to keep alive."
    end
else
    if not test -d $client_dir/node_modules
        if set -q _flag_no_install
            echo "error: $client_dir/node_modules is missing; run 'npm install' or drop --no-install." >&2
            __assistant_stop_backend_now
            exit 1
        end
        echo "→ installing client dependencies (npm install)"
        cd $client_dir; or exit 1
        npm install
        set -l install_status $status
        cd $root
        if test $install_status -ne 0
            echo "error: npm install failed." >&2
            __assistant_stop_backend_now
            exit 1
        end
    end

    cd $client_dir; or exit 1
    if set -q _flag_web
        echo "→ starting the browser preview (MockClient; the backend is unused)"
        npm run dev
    else if command -q nix-shell
        echo "→ starting the native client in nix-shell"
        nix-shell --run 'npm run tauri dev'
    else
        echo "note: nix-shell not found; starting the native client in this environment." >&2
        npm run tauri dev
    end
    set client_status $status
    cd $root
end

if test -n "$backend_pid"
    echo "→ stopping the API (pid $backend_pid)"
end
__assistant_stop_backend_now

exit $client_status
