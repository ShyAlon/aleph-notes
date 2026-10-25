# Backend

Python 3.12 recommended. Install from the repository root with `scripts/bootstrap.sh`; run using `scripts/run-backend.sh`. Tests use injected capture/transcription adapters without microphone permission, model downloads, or network calls. Audio capture uses PortAudio through sounddevice; inference uses Faster-Whisper CPU int8. See ../docs for lifecycle and recovery semantics.
