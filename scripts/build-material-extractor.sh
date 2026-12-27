#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p frontend/.build
output="$PWD/frontend/.build/material-extractor"
if [[ ! -x "$output" || scripts/extract-material.swift -nt "$output" ]]; then
    swiftc -O -module-cache-path "${CLANG_MODULE_CACHE_PATH:-/tmp/aleph-material-cache}" scripts/extract-material.swift -o "$output"
fi
printf '%s\n' "$output"
