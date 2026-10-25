#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
swift build --package-path frontend -c release
app="dist/Aleph Notes.app"
mkdir -p "$app/Contents/MacOS"
cp frontend/.build/release/AlephNotes "$app/Contents/MacOS/"
cp frontend/AlephNotes/Resources/Info.plist "$app/Contents/Info.plist"
echo "Built $app (unsigned development app; backend installed separately)."
