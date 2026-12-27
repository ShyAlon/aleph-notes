# Scripts

bootstrap.sh installs BlackHole 2ch through Homebrew on macOS if its driver is missing, then creates a Python 3.12 venv and installs backend/test dependencies. Homebrew must already be installed; the script prints instructions if it is missing. BlackHole installation may prompt for an administrator password. Restart your Mac after a new driver installation, then configure audio routing in Audio MIDI Setup.

run-backend.sh starts one private Unix socket server. run-dev.sh runs backend alongside SwiftUI and stops it when Swift exits. package-release.sh produces an unsigned frontend development bundle.

## Setup and debug launcher

Run `./scripts/setup-and-run-debug.sh`. It checks macOS/Swift, reuses a compatible venv, verifies installed package versions and dependency consistency, checks the BlackHole driver, checks Whisper's local model assets, and reuses a validated speaker model. It installs/downloads only missing or incompatible components and then launches with ALEPH_LOG_LEVEL=DEBUG and an explicit Swift debug build. Environment variables in .env.example are honored if exported; no .env file is sourced automatically.

Flags: --no-speakers skips optional speaker dependencies/models, --no-blackhole skips the system audio driver, --setup-only omits launch. --help lists usage. Speaker setup cannot bypass model terms and may prompt for a read token on the first download. Missing credentials in a non-interactive shell produce an actionable error; no token is written by the scripts. Completed local speaker validation is recorded using model file metadata and runtime versions, so unchanged reruns avoid model reloads and token prompts. Changed models/runtimes trigger validation again.

run-dev.sh refuses to start a second backend session, waits for a healthy private socket before opening the UI, and shuts down its own backend on exit. It never stops a backend it did not start.

Run scripts/test-frontend.sh for native checks of local clocks (including DST/midnight), Unicode transcript formatting, chronological output, and ZIP text roundtripping/contents. These checks use synthetic content and never read a real meeting.

setup-review.sh checks the local Ollama service and configured model before pulling anything. Default model gemma3:4b; override ALEPH_REVIEW_MODEL for both setup and backend. It forces a local Ollama host. Manual review is never triggered by setup or recording automatically.

`./scripts/audit-process.py` summarizes processing timings, Ollama loading/token throughput, checkpoint reuse, and unfinished operations from the private rotating audit logs. Use `--json` for a machine-readable report, or filter by `--review-id`, `--meeting-id`, or `--session-id`. See [processing audit](../docs/processing-audit.md) for coverage and interpretation.

The development launcher and release packager run `python3 scripts/update-build-info.py` before compiling. The menu bar menu shows **Build N**. The number increments when application/backend/launcher source changes and stays stable for unchanged sources. Release bundles also receive the matching `CFBundleVersion`. When building directly with Swift, run the stamp command first.

`compare-transcription.sh` prepares a retained-audio sample and compares the current recognizer, beam size 5, and ivrit.ai's Hebrew Turbo model. It checkpoints each 30-second chunk, runs models sequentially with two CPU threads, and writes separate timing/memory/accuracy reports without changing app transcripts. See [Hebrew comparison](../docs/transcription-comparison.md) for the prepare/run/score commands, reference checking, and private output files.

`build-material-extractor.sh` builds the local PDFKit/Vision helper only when its source changed. `run-backend.sh` and the app packager call it automatically. No model or Python package download is needed for PDF/PPTX extraction. See `docs/lecture-materials.md` for limits and the retained-audio experiment.

`setup-ocr.sh` checks for an existing Tesseract binary and Hebrew/English traineddata before installing/downloading. Packaging includes the two language files; runtime OCR is local and uses one thread. `test-material-extractor.sh` verifies scanned PDFs, mixed selectable/image PDFs, images and PPTX embedded images retain both languages.

`benchmark-audio-filters.py /path/to/chunk.flac --seconds 120 --repeats 3 --output /tmp/filter-report.json` compares optional preprocessing costs in fresh local processes. It runs no speech model, changes no source audio, and measures filter CPU/wall time and sampled RSS. Use `audit-process.py --meeting-id ID` for live filter and end-to-end transcription spans. See [audio filters](../docs/audio-filters.md) for accuracy A/B testing and measurement limits.
