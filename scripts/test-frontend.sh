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
    frontend/AlephNotes/Services/RotatingAppLog.swift \
    frontend/AlephNotes/Transcript/TitleTextField.swift \
    frontend/Tests/TitleEditorBindingChecks.swift \
    frontend/Tests/SpeakerFilterChecks.swift \
    frontend/Tests/SidebarProgressChecks.swift \
    frontend/Tests/TranscriptChecks.swift -o frontend/.build/transcript-checks
frontend/.build/transcript-checks

swiftc -parse-as-library -module-cache-path frontend/.build/transcript-check-cache \
    frontend/AlephNotes/Services/SocketClient.swift \
    frontend/AlephNotes/Services/Diagnostics.swift \
    frontend/AlephNotes/Services/RotatingAppLog.swift \
    frontend/AlephNotes/Services/BackendLock.swift \
    frontend/AlephNotes/Services/BackendStartupDecision.swift \
    frontend/Tests/BackendConnectionChecks.swift -o frontend/.build/backend-connection-checks
frontend/.build/backend-connection-checks

swiftc -parse-as-library -module-cache-path frontend/.build/transcript-check-cache \
    frontend/AlephNotes/Services/ProcessingWaitEstimate.swift \
    frontend/Tests/ProcessingWaitChecks.swift -o frontend/.build/processing-wait-checks
frontend/.build/processing-wait-checks

swiftc -parse-as-library -module-cache-path frontend/.build/transcript-check-cache \
    frontend/AlephNotes/Services/DebugSnapshot.swift \
    frontend/AlephNotes/Services/ProcessingWaitEstimate.swift \
    frontend/Tests/DebugSnapshotChecks.swift -o frontend/.build/debug-snapshot-checks
frontend/.build/debug-snapshot-checks

swiftc -parse-as-library -module-cache-path frontend/.build/transcript-check-cache \
    frontend/AlephNotes/Services/RotatingAppLog.swift \
    frontend/AlephNotes/Services/SocketClient.swift \
    frontend/AlephNotes/Services/Diagnostics.swift \
    frontend/Tests/RotatingLogChecks.swift -o frontend/.build/rotating-log-checks
frontend/.build/rotating-log-checks


swiftc -parse-as-library -module-cache-path frontend/.build/transcript-check-cache \
    frontend/AlephNotes/Models/Meeting.swift \
    frontend/AlephNotes/Services/SavedSessionReader.swift \
    frontend/AlephNotes/Services/SocketClient.swift \
    frontend/AlephNotes/Services/Diagnostics.swift \
    frontend/AlephNotes/Services/RotatingAppLog.swift \
    frontend/Tests/SavedSessionChecks.swift -o frontend/.build/saved-session-checks
frontend/.build/saved-session-checks

swiftc -parse-as-library -module-cache-path frontend/.build/transcript-check-cache \
    frontend/AlephNotes/Transcript/RecordingButton.swift \
    frontend/Tests/RecordingButtonChecks.swift -o frontend/.build/recording-button-checks
frontend/.build/recording-button-checks

swiftc -parse-as-library -module-cache-path frontend/.build/transcript-check-cache \
    frontend/AlephNotes/Services/QuitPolicy.swift \
    frontend/Tests/QuitPolicyChecks.swift -o frontend/.build/quit-policy-checks
frontend/.build/quit-policy-checks

swiftc -parse-as-library -module-cache-path frontend/.build/transcript-check-cache \
    frontend/AlephNotes/Services/WindowContentLayout.swift \
    frontend/Tests/WindowLayoutChecks.swift -o frontend/.build/window-layout-checks
frontend/.build/window-layout-checks

swiftc -parse-as-library -module-cache-path frontend/.build/transcript-check-cache \
    frontend/AlephNotes/Services/AppUpdater.swift \
    frontend/AlephNotes/Services/SocketClient.swift \
    frontend/AlephNotes/Services/Diagnostics.swift \
    frontend/AlephNotes/Services/RotatingAppLog.swift \
    frontend/Tests/AppUpdaterChecks.swift -o frontend/.build/app-updater-checks
frontend/.build/app-updater-checks

# Pomodoro uses wall-clock deadlines so pauses and system sleep do not drift.
swiftc -parse-as-library -module-cache-path frontend/.build/transcript-check-cache \
    frontend/AlephNotes/Pomodoro/PomodoroClock.swift \
    frontend/Tests/PomodoroChecks.swift -o frontend/.build/pomodoro-checks
frontend/.build/pomodoro-checks

# Regression: termination requested by a Swift task must allow async shutdown.
swiftc -parse-as-library -module-cache-path frontend/.build/transcript-check-cache \
    frontend/AlephNotes/Services/SocketClient.swift \
    frontend/AlephNotes/Services/Diagnostics.swift \
    frontend/AlephNotes/Services/RotatingAppLog.swift \
    frontend/AlephNotes/Services/AppUpdater.swift \
    frontend/Tests/UpdateTerminationChecks.swift -o frontend/.build/update-termination-checks
frontend/.build/update-termination-checks
