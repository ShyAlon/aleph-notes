# Scripts

bootstrap.sh installs BlackHole 2ch through Homebrew on macOS if its driver is missing, then creates a Python 3.12 venv and installs backend/test dependencies. Homebrew must already be installed; the script prints instructions if it is missing. BlackHole installation may prompt for an administrator password. Restart your Mac after a new driver installation, then configure audio routing in Audio MIDI Setup.

run-backend.sh starts one private Unix socket server. run-dev.sh runs backend alongside SwiftUI and stops it when Swift exits. package-release.sh produces an unsigned frontend development bundle.

## Setup and debug launcher

Run `./scripts/setup-and-run-debug.sh`. It checks macOS/Swift, reuses a compatible venv, verifies installed package versions and dependency consistency, checks the BlackHole driver, checks Whisper's local model assets, and reuses a validated speaker model. It installs/downloads only missing or incompatible components and then launches with ALEPH_LOG_LEVEL=DEBUG and an explicit Swift debug build. Environment variables in .env.example are honored if exported; no .env file is sourced automatically.

Flags: --no-speakers skips optional speaker dependencies/models, --no-blackhole skips the system audio driver, --setup-only omits launch. --help lists usage. Speaker setup cannot bypass model terms and may prompt for a read token on the first download. Missing credentials in a non-interactive shell produce an actionable error; no token is written by the scripts. Completed local speaker validation is recorded using model file metadata and runtime versions, so unchanged reruns avoid model reloads and token prompts. Changed models/runtimes trigger validation again.

run-dev.sh refuses to start a second backend session, waits for a healthy private socket before opening the UI, and shuts down its own backend on exit. It never stops a backend it did not start.

Run scripts/test-frontend.sh for native checks of local clocks (including DST/midnight), Unicode transcript formatting, chronological output, and ZIP text roundtripping/contents. These checks use synthetic content and never read a real meeting.

setup-review.sh checks the local Ollama service and configured model before pulling anything. Default model gemma3:12b; override ALEPH_REVIEW_MODEL for both setup and backend. It forces a local Ollama host. Manual review is never triggered by setup or recording automatically.
