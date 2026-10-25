#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p frontend/.build/transcript-check-cache
swiftc -parse-as-library -module-cache-path frontend/.build/transcript-check-cache \
    frontend/AlephNotes/Models/Meeting.swift \
    frontend/AlephNotes/Services/TranscriptText.swift \
    frontend/AlephNotes/Services/TranscriptArchive.swift \
    frontend/AlephNotes/Services/SocketClient.swift \
    frontend/AlephNotes/Services/Diagnostics.swift \
    frontend/AlephNotes/Transcript/TitleTextField.swift \
    frontend/Tests/TitleEditorBindingChecks.swift \
    frontend/Tests/TranscriptChecks.swift -o frontend/.build/transcript-checks
frontend/.build/transcript-checks
