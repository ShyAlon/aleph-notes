# Debugging

For automatic setup checks followed by a debug launch, run `./scripts/setup-and-run-debug.sh`. It skips installed dependencies and cached/validated models. To launch an already configured checkout with verbose backend request timing:

```sh
cd /Users/shyalon/development/alpha-whisper
ALEPH_LOG_LEVEL=DEBUG scripts/run-dev.sh
```

Backend diagnostics appear in Terminal and in `~/Library/Application Support/AlephNotes/logs/backend.log` (or `$ALEPH_DATA_DIR/logs/backend.log`). Settings → Open Logs Folder opens that location. Files contain JSON lines with UTC time, severity, thread, event, and operation context. They rotate at 5 MiB with three backups. INFO is the default; DEBUG adds successful GET request timing, including live polling. Request bodies and search query strings are excluded.

Follow backend logs in another Terminal:

```sh
tail -F "$HOME/Library/Application Support/AlephNotes/logs/backend.log"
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
