#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "$(uname -s)" == "Darwin" ]]; then
    if [[ -d /Library/Audio/Plug-Ins/HAL/BlackHole2ch.driver ]]; then
        echo "BlackHole 2ch is already installed."
    else
        if ! command -v brew >/dev/null 2>&1; then
            echo "Homebrew is required to install BlackHole 2ch. Install it from https://brew.sh, then rerun this script." >&2
            exit 1
        fi
        brew install --cask blackhole-2ch
        echo "Restart your Mac after setup to activate BlackHole 2ch."
    fi
fi
"${PYTHON:-python3.12}" -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e './backend[test]'
