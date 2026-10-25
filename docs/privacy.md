# Privacy and recovery

Meeting content is processed locally. Model setup requires an explicit initial download; normal inference only reads cached weights. No analytics or upload path is implemented. Uvicorn access logging is disabled, and transcript contents are not logged. No app-level encryption is provided; use FileVault for disk protection. Other processes running as the same user may read application data.

Permission and recording consent are the operator's responsibility. macOS grants capture permission to the Python host in development. A native frontend permission description does not grant Python microphone permission.

Completed chunk audio is deleted after transcript commit. Failed/queued WAV files remain for recovery and consume disk. There is no automatic retention period. Delete a stopped meeting using its sidebar context menu or the detail pane; confirmation removes its database rows and retained audio folder. Deletion does not securely erase historical SQLite pages, backups, or diagnostic IDs. To remove all content, stop both processes and delete the application data directory, including WAL files and audio. A crash may leave orphan audio; inspect that folder when reviewing retention. Do not run cleanup against active recording files.

Diagnostic logs contain UTC timestamps, severity, package versions, model configuration, local paths, generated meeting/chunk/request IDs, operation timings, and exception stack traces. Application code does not log transcript text, meeting titles, search queries, request bodies, or audio samples. Exceptions can include local file paths and operating-system details; review logs before sharing. Files rotate at 5 MiB with three backups, under the application's private logs directory. macOS unified logs separately contain frontend request failures and warning changes.

In speaker-label mode, completed chunk audio is retained until meeting-wide diarization succeeds; failed speaker jobs retain audio for retry. Local diarization forces offline Hugging Face access and disables pyannote metrics. See speakers.md for explicit model provisioning.

Speaker-mode audio retention uses lossless FLAC; ordinary recording uses WAV. Compression changes storage size, not retention rules. Low-disk protection stops capture rather than silently deleting retained or pending meeting audio.

Manual review uses a local Ollama model and persists candidate context/entities and proposals locally in SQLite. Transcription and diarization audio deletion is suppressed for recordings created with Retain audio for debugging. Confirmed cleanup preserves text and skips files still needed by a job. Review content is not written to diagnostic logs. See manual-review.md.
