#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
if .venv/bin/python scripts/setup_checks.py backend-ready >/dev/null 2>&1; then
    echo "Aleph backend is already running. Stop the existing app/backend before launching another session." >&2
    exit 1
fi
scripts/run-backend.sh &
backend_pid=$!
cleanup() {
    if kill -0 "$backend_pid" 2>/dev/null; then kill "$backend_pid" 2>/dev/null || true; fi
    wait "$backend_pid" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
ready=false
for ((attempt=0; attempt<60; attempt++)); do
    if ! kill -0 "$backend_pid" 2>/dev/null; then
        echo "Backend exited during startup; see the error above or backend.log." >&2
        exit 1
    fi
    if .venv/bin/python scripts/setup_checks.py backend-ready >/dev/null 2>&1; then
        ready=true
        break
    fi
    sleep 0.25
done
if ! $ready; then echo "Backend startup timed out; see backend.log." >&2; exit 1; fi
python3 scripts/update-build-info.py
swift run --configuration debug --package-path frontend AlephNotes
