# Debugging

For automatic setup checks followed by a debug launch, run `./scripts/setup-and-run-debug.sh`. It skips installed dependencies and cached/validated models. To launch an already configured checkout with verbose backend request timing:

```sh
cd /Users/shyalon/development/alpha-whisper
ALEPH_LOG_LEVEL=DEBUG scripts/run-dev.sh
```

Backend diagnostics appear in Terminal and in `~/Library/Application Support/AlephNotes/logs/app.log` (or `$ALEPH_DATA_DIR/logs/app.log`). Settings → Open Logs Folder opens that location. Files contain JSON lines with UTC time, severity, thread, event, and operation context. They rotate at 2 MiB with fifteen backups (16 files total). INFO is the default; DEBUG adds successful GET request timing, including live polling. Request bodies and search query strings are excluded.

Follow backend logs in another Terminal:

```sh
tail -F "$HOME/Library/Application Support/AlephNotes/logs/app.log"
```

Frontend failures use macOS unified logging. In Console, filter for subsystem `local.aleph.notes`, or stream them:

```sh
log stream --level debug --predicate 'subsystem == "local.aleph.notes"'
```

API failures displayed by the app include an HTTP status and request ID; match that ID against `api.request` and `api.unhandled_error`. Transcription failures are background jobs, so correlate their meeting_id/chunk_number with `audio.chunk_written`, `transcription.chunk_started`, and `transcription.chunk_failed`. Failures include a traceback; successful chunks include elapsed seconds and segment counts. Model loading and memory pause/resume events are separate. Capture callback warnings are logged by the writer thread rather than performing log I/O on the audio callback. `/health` also reports transcription worker liveness and the latest worker error.

## metadata_errors decoder failure

Faster-Whisper 1.2.1 calls PyAV's removed `metadata_errors` argument when installed with PyAV 19. The project now requires `av>=11,<19`; the tested version is 18.1.0. See [upstream report](https://github.com/SYSTRAN/faster-whisper/issues/1589). Reinstall dependencies in an older checkout with:

```sh
.venv/bin/python -m pip install -e './backend[test]'
```

Stop and restart both processes after updating dependencies. Select the affected meeting and click **Retry failed audio chunks**. Retained chunks are requeued; no new recording is needed. The decoder regression test runs real Faster-Whisper/PyAV decoding on a synthetic WAV without downloading or loading a model.

When reporting another problem, include the relevant backend event plus its traceback, nearby events with the same meeting/chunk/request IDs, and startup versions from `service.initialize`. Review diagnostics for local paths before sharing. Do not send the SQLite database or meeting audio just to report an error.


### Dock launch waits for a previous shutdown

A backend can remain alive while its current speaker/model call finishes and checkpoints are committed. The Dock launcher probes its lifetime lock and displays a waiting status rather than starting duplicate backends. It can be quit while waiting without terminating an externally owned job. Socket health probes use a one-second timeout; the usual API read timeout remains five seconds. Transient polling connection errors clear on recovery and do not overwrite operation errors.

The Uvicorn server now owns the single listening socket directly (`run(sockets=[listener])`), so shutdown closes it before waiting for worker cleanup. Previously a duplicate listener could accept connections with no HTTP handler during shutdown, causing macOS errno 35 on reads. HTTP responses stop reading after the declared Content-Length rather than depending on peer EOF. The non-GUI BackendConnectionChecks harness verifies lock probing and response framing; the shutdown test pauses a worker save and verifies the listener refuses new connections.

Waiting for a previous backend now shows elapsed wait time and a rough remaining-time range for the current processing step. It uses completed audit spans normalized by audio duration, or live speaker-model batch counts when available. Speaker progress events are rate-limited to once every five seconds (plus step changes and completion) and exclude audio/model artifacts. Estimates are not an overall meeting completion deadline: later steps can still take time. Missing history, stale heartbeats, or a run exceeding its historical range are labeled explicitly instead of displaying a fictitious countdown. Legacy backends can provide a history-based estimate from existing audit logs; live batch estimates require the updated backend. Audit reads are bounded and run off the UI thread every ten seconds; elapsed wait updates between reads.

### In-app Debug Console

Choose **Debug Console…** from the menu bar menu or Settings. It shows the active model stage, session (when known), speaker batch counts, the last observed queue, backend CPU/RSS, system CPU, and recent metadata events. Backend CPU is calculated from CPU-time deltas: 100% means one fully occupied core, so values above 100% are normal for parallel work. System CPU is the share of all cores across all apps. Ollama is a separate process; its CPU and GPU memory are not included in backend figures. Samples older than 35 seconds are labeled stale. Idle periods may retain a stale last sample rather than claim current usage.

Use Live to stop/start tail updates, filter by text, show only warnings/errors, copy sanitized diagnostics, or open the full logs folder. Pause/Resume uses the same processing controls as the main window. The console reads bounded tails from audit and backend logs off the UI thread every two seconds only while open, so it still works during backend shutdown or startup. It does not execute terminal commands or reveal prompt/transcript text. Stack locations and error types remain in app.log; arbitrary exception messages are excluded to protect transcript content.

Speaker voice embeddings are compute intensive. Transcription and speaker labeling use separate inference libraries: `ALEPH_TRANSCRIPTION_THREADS` controls CTranslate2, while `ALEPH_SPEAKER_THREADS` now defaults PyTorch tensor work to two threads (range 1–8) when loading the speaker model. This is not a hard process-wide CPU/power cap; other native library threads may still run. The setting takes effect in the updated backend on the next model load; current inference is not interrupted or reconfigured remotely.

/health now reports the backend's startup build number. It is captured when the backend imports its generated build_info module, not read dynamically from the updated app files. The launcher stamps both Swift and Python build metadata before starting the backend. The UI warns when the running backend is older/different or lacks a version field; replacing an app bundle does not upgrade code in an already-running backend. Queued audio remains on disk and is transcribed after the updated backend starts. Do not force-kill a backend just to clear this warning during an unfinished model pass.


The packaged app now rechecks backend availability on launch, Dock reopening, foreground activation, and transport failures during UI polling. It starts the local backend itself when the lifetime lock is free, and restarts after its previously owned process exits. A healthy existing backend is reused; a backend finishing saved work is allowed to release its lock before a replacement starts. Startup failures use a 30-second retry backoff to avoid a crash/relaunch loop; clicking the Dock icon requests another check. Quit calls `/app/shutdown` for an app-owned backend and waits for the process and its lifetime lock to close. During processing, the app offers to pause at a safe point, finish processing, or stay open. The backend saves any active recording before shutting down. Rotating file logs remain available after exit. No Terminal launch is needed for a configured local checkout.

### Unified application log

`logs/app.log`, `app.log.1` … `app.log.15` are the only newly written application log set. Each is capped at 2,097,152 bytes (2 MiB), for a maximum 32 MiB of log data. The zero-byte app.log.lock coordinates frontend/backend writes and rotation. Both writers reopen after rotation, so records do not leak into old archives or interleave. Large individual records are replaced with a truncation marker; logging failures are reported safely, and backend /health surfaces file-write errors.

INFO action/audit records and all warnings/errors are retained even if console verbosity is ERROR. DEBUG adds polling request timings. Frontend writes run on a utility queue and flush on normal Quit. Backend stdout/stderr is drained through bounded pipes; structured records are not duplicated, and non-JSON bootstrap output records only category/byte metadata. A growing launcher.log is no longer created. Old backend.log/audit.jsonl/launcher.log files are retained as legacy history; readers continue to support them, but new code writes app.log.

User actions are semantic application commands and transitions, not raw mouse/keyboard capture. Titles, transcript/prompt/response contents, search queries, clipboard contents, names, audio and tokens are excluded. API handling now shares one encode/send/decode error path instead of repeating catches in every method. Errors include type, location, request ID/status where available; known compatibility errors have a safe fixed hint. Debug Console filters and diagnostic copies read this same file.

### Restart from the app

Use **Settings → Restart backend**, **Debug Console → Restart backend**, or the version notice button. Stop recording first; both the UI and backend refuse restart during capture. The app waits for the current processing operation to save, then launches a replacement backend. Completed work and queued audio are retained. Reopening a rebuilt app updates its UI; restarting only the backend does not update an older frontend. Legacy app-owned backends use their original graceful shutdown path once; older externally launched backends must first be stopped with Control-C in their Terminal.
