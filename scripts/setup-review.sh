#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
export OLLAMA_HOST=127.0.0.1:11434
model="${ALEPH_REVIEW_MODEL:-gemma3:12b}"
if [[ "$model" == *cloud* ]]; then echo "Choose a local review model; cloud tags are not supported." >&2; exit 1; fi
if ! command -v ollama >/dev/null 2>&1; then
    echo "Install Ollama from https://ollama.com/download, start it, then rerun this script." >&2
    exit 1
fi
if ! ollama list >/dev/null 2>&1; then
    echo "Start Ollama (open its macOS app or run ollama serve), then rerun this script." >&2
    exit 1
fi
if ollama show "$model" >/dev/null 2>&1; then
    echo "Review model $model is already installed; skipping download."
else
    ollama pull "$model"
fi
echo "Ready. Choose a completed meeting in Aleph Notes → Review → Start review."
