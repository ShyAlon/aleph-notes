#!/bin/bash
# Idempotent setup, followed by a debug run. No credentials are written to disk.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."

speakers=true
blackhole=true
setup_only=false
while [[ $# -gt 0 ]]; do
    case "$1" in
        --no-speakers) speakers=false ;;
        --no-blackhole) blackhole=false ;;
        --setup-only) setup_only=true ;;
        -h|--help)
            cat <<'HELP'
Usage: scripts/setup-and-run-debug.sh [--no-speakers] [--no-blackhole] [--setup-only]

Checks dependencies and cached model weights before installing/downloading.
By default includes BlackHole and the optional speaker model. The first speaker
setup needs acceptance of its Hugging Face model terms and a read token.
--no-speakers  Skip optional speaker runtime/model setup; keep saved settings.
--no-blackhole Skip BlackHole setup for microphone-only recording.
--setup-only   Perform setup checks/repairs without launching the app.
PYTHON can select the interpreter for a new venv (default python3.12).
HELP
            exit 0 ;;
        *) echo "Unknown option: $1 (use --help)" >&2; exit 2 ;;
    esac
    shift
done

if [[ "$(uname -s)" != Darwin ]]; then
    echo "Aleph Notes requires macOS." >&2
    exit 1
fi
if ! command -v swift >/dev/null 2>&1 || ! xcrun --find swiftc >/dev/null 2>&1; then
    echo "Install Xcode command line tools first: xcode-select --install" >&2
    exit 1
fi
if [[ ! -x .venv/bin/python ]] || ! .venv/bin/python -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    interpreter="${PYTHON:-python3.12}"
    if ! command -v "$interpreter" >/dev/null 2>&1; then
        echo "Python 3.12 is required for setup. Install it or set PYTHON to a compatible interpreter." >&2
        exit 1
    fi
    "$interpreter" -c 'import sys; sys.exit(sys.version_info < (3, 11))'
    echo "Creating Python virtual environment…"
    "$interpreter" -m venv .venv
fi

extras=./backend
probe_args=(dependencies)
if $speakers; then extras='./backend[speakers]'; probe_args=(dependencies --speakers); fi
if .venv/bin/python scripts/setup_checks.py "${probe_args[@]}" && .venv/bin/python -m pip check; then
    echo "Python dependencies are ready; skipping installation."
else
    echo "Installing missing or incompatible Python dependencies…"
    .venv/bin/python -m pip install -e "$extras"
    .venv/bin/python scripts/setup_checks.py "${probe_args[@]}"
    .venv/bin/python -m pip check
fi

if $blackhole; then
    if [[ -d /Library/Audio/Plug-Ins/HAL/BlackHole2ch.driver ]]; then
        echo "BlackHole 2ch is ready; skipping installation."
    elif ! command -v brew >/dev/null 2>&1; then
        echo "Install Homebrew from https://brew.sh for BlackHole, or use --no-blackhole for microphone-only recording." >&2
        exit 1
    elif brew list --cask blackhole-2ch >/dev/null 2>&1; then
        echo "BlackHole is already installed. A macOS restart may be required to activate its driver."
    else
        brew install --cask blackhole-2ch
        echo "BlackHole installed. A macOS restart may be required to activate it."
    fi
fi

if .venv/bin/python scripts/setup_checks.py whisper; then
    echo "Whisper model is cached; skipping download."
else
    echo "Provisioning the Whisper model (internet required once)…"
    .venv/bin/python scripts/setup_checks.py download-whisper
fi
if $speakers; then
    if .venv/bin/python scripts/setup_checks.py speakers; then
        echo "Speaker model is ready; skipping download and validation."
    else
        .venv/bin/python scripts/setup-speakers.py
    fi
fi

scripts/setup-ocr.sh

if $setup_only; then echo "Setup complete."; exit 0; fi
export ALEPH_LOG_LEVEL=DEBUG
# Setup may have downloaded weights. Runtime still uses local files only.
export ALEPH_LOCAL_MODEL_ONLY=true
echo "Starting Aleph Notes with a debug Swift build and DEBUG backend logs…"
exec scripts/run-dev.sh
