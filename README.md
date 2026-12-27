# Aleph Notes

Private Hebrew meeting transcription for macOS 14+, designed for Apple Silicon.
SwiftUI menu bar application ↔ HTTP over a private Unix socket ↔ Python workers ↔ SQLite.
Audio and text stay on this Mac. No meeting bot, cloud sync, summaries, vector search, RAG, or chat. Optional local speaker labeling is available after model setup.

## Get started

One-command setup and debug launch (checks existing dependencies and cached models first):

```sh
./scripts/setup-and-run-debug.sh
```

The first speaker-model setup requires accepting the model terms and providing a Hugging Face read token; it prompts without saving the token. Use `--no-speakers` to skip optional speaker provisioning, `--no-blackhole` for microphone-only setup, or `--setup-only` to prepare without launching. Recording saves audio only. Transcription, refinement, speaker identification and review run only when added to the processing queue from a meeting’s actions. A missing speaker model does not prevent recording. Python 3.12 and Xcode command line tools must already be installed; Homebrew is needed only when BlackHole is missing. Runtime uses cached models, a debug Swift build, and DEBUG backend logs. Stop any existing app/backend session before launching another.

Manual setup:

1. Install Python 3.12, Xcode command line tools, and [Homebrew](https://brew.sh).
2. Run `scripts/bootstrap.sh`. On macOS, this also installs BlackHole 2ch if its driver is missing. Restart your Mac after a new BlackHole installation.
3. Provision the model once while online: `.venv/bin/python -c 'from faster_whisper import WhisperModel; WhisperModel("large-v3-turbo", device="cpu", compute_type="int8")'`. This downloads model weights; it sends no meeting audio. Normal runs use cached weights only.
4. Run `scripts/run-dev.sh`. Or start `scripts/run-backend.sh` and open `frontend/Package.swift` in Xcode, then run the AlephNotes target.
5. Select the input in Settings before recording. Grant microphone permission to the backend host (Terminal during development).

Set environment variables in both processes before launching. See `.env.example`; scripts do not automatically source `.env`.
`ALEPH_LANGUAGE=he` favors Hebrew; use `en` for English or an empty value for per-chunk detection.

## Capture setup

In Audio MIDI Setup, create a Multi-Output Device containing BlackHole and your speakers/headphones. Route meeting output to it and select BlackHole in Aleph Notes. BlackHole alone contains remote participants, not your microphone. To include both, provide an upstream mixed mono input; aggregate devices alone do not mix signals. The V1 backend captures one selected CoreAudio input through sounddevice/PortAudio at 16 kHz mono. AVAudioEngine capture is a future native adapter.

## Development and verification

```sh
.venv/bin/python -m pytest -c backend/pyproject.toml
.venv/bin/python scripts/smoke-backend.py
swift build --package-path frontend
scripts/package-release.sh
```

Build a local Dock app with `scripts/package-release.sh` (or `scripts/package-release.sh debug`). It creates `dist/Aleph Notes.app` with an icon, starts the configured checkout's backend when needed, and saves capture and stops the app-owned backend on Quit. During processing, Quit offers to pause, finish processing, or keep the app open. Click its Dock icon to reopen the single window; right-click → Quit or use ⌘Q to exit. Run `python3 scripts/pin-to-dock.py` to pin it. Other Dock items are preserved.

When local code changes or the app and backend versions differ, **Update Available** appears in the top bar and app menu. Click once to rebuild the app and its bundled tools, save recording and processing work, and restart automatically with the updated backend. A progress bar shows the current stage, compiler task counts, elapsed time, and when output goes quiet; **View update log** opens the live log. Updates use the current checkout; they do not pull repository changes. A build failure leaves the current app open. Manual backend recovery remains in Debug Console. Older bundles need `scripts/package-release.sh` once to install this flow.

This is an ad-hoc-signed local app, not a self-contained installer: keep this checkout, its `.venv`, and cached models in place. Rebuild after moving the checkout. A backend already started in Terminal is reused and remains owned by that Terminal session. Quit stops recording through the UI; it does not terminate an externally started backend. Xcode opens the Swift package directly; no generated `.xcodeproj` is required.

Implemented: chunked PCM WAV capture, persistent transcription queue with retry, cached Faster-Whisper model, meeting lifecycle with renaming/deletion, live transcript polling, literal Hebrew/English search, input/chunk settings, resource warnings, and Unix socket IPC. Completed audio is deleted after transcript commit. Failed/pending audio is retained.

Faster-Whisper uses CPU int8 here, not Metal. See [upstream usage](https://github.com/SYSTRAN/faster-whisper#usage). Startup <2 seconds, recording CPU <2%, RAM <4 GB average/<6 GB peak, <5 seconds per chunk, 4+ hour meetings, and <500 MB text database per 100 hours are **unverified targets**, not benchmarks. Pending audio can grow if transcription falls behind.

Read [the documentation](docs/README.md) for behavior, recovery, limitations, and API contracts.

## Diagnostics

Run `ALEPH_LOG_LEVEL=DEBUG scripts/run-dev.sh` for verbose backend requests. Structured actions, processing events, warnings, error types and stack locations go to `~/Library/Application Support/AlephNotes/logs/app.log`; Settings → Open Logs Folder opens the directory. Frontend actions/errors share this file, including when the backend is unavailable. See [debugging and the metadata_errors fix](docs/debugging.md).

Right-click a meeting to **Rename…** or **Delete…**, or use the buttons above its transcript. Stop recording before deleting that meeting. Use **Open Window** in the menu bar to bring the app window back.

## Speaker labels and window behavior

The app uses one main window; **Open Window** brings it forward. Settings opens inside that window. Optional anonymous speaker labels support more than two speakers and are assigned after recording stops. See [speaker model setup and limitations](docs/speakers.md). New speaker-enabled recordings retain audio until labeling succeeds. Older meetings whose audio was already deleted cannot be relabeled.

Speaker-enabled recordings store lossless FLAC directly, then remove it after successful labeling. At 16 kHz mono PCM16, even the uncompressed baseline is about 173 MB for 90 minutes; FLAC savings vary. Recording is refused or automatically stopped below 512 MiB free space by default. Settings shows current free space. See [speaker storage behavior](docs/speakers.md).

## Transcript actions

Click the selected meeting title to edit it inline; Enter saves and Escape cancels. Every sidebar row has an actions menu for Rename and Delete, also available by right-click. Copy sends the whole selected transcript to the clipboard. Export ZIP opens a save dialog and writes a ZIP containing one UTF-8 transcript.txt, with meeting title, local date/time zone, speaker labels, and local clock times. The active text filter does not limit copy/export; unfinished processing exports the current snapshot. Times remain UTC in SQLite and are displayed in the Mac’s local time zone, including daylight saving changes.

## Manual review and retained audio

Choose a completed meeting → **Review → Start review**. The UI reports context/entity scan, correction scan, optional audio rechecks, and comparison preparation, with per-phase section counts. Accept/reject suggestions individually; nothing is applied automatically. Use **Original** to compare or copy/export the original version. Run `./scripts/setup-review.sh` once to check local Ollama/model readiness. See [manual review](docs/manual-review.md).

Settings → **Retain audio for debugging** keeps compressed FLAC for future review. Retained sizes and confirmed cleanup actions are in Settings; the menu bar also offers **Clean up retained audio…**. Audio still needed by a job is protected, and transcripts are preserved.

Manual review now defaults to the smaller `gemma3:4b`, processing bounded sections sequentially with a 4096-token context window. Override a previous large-model environment setting explicitly with `ALEPH_REVIEW_MODEL=gemma3:4b ./scripts/run-dev.sh`. Prompts tell the model to ignore punctuation-only polish before generation; filtering is a fallback.

Lecture slide context: drop a PDF/PPTX into **Lecture materials** before recording. Extraction is local, without an LLM, and ready vocabulary guides the next chunk. See [lecture materials, cleanup and comparison experiment](docs/lecture-materials.md).
