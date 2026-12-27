#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
export ALEPH_DATA_DIR="${ALEPH_DATA_DIR:-$HOME/Library/Application Support/AlephNotes}"
mkdir -p "$ALEPH_DATA_DIR"
if [[ -z "${ALEPH_DOCUMENT_EXTRACTOR:-}" ]]; then
    export ALEPH_DOCUMENT_EXTRACTOR="$(scripts/build-material-extractor.sh)"
fi
python3 scripts/update-build-info.py
exec .venv/bin/python -m aleph_backend.serve
