# Local speaker labels

Aleph Notes can assign meeting-local **Speaker #1**, **Speaker #2**, **Speaker #3**, etc. The number is inferred, with no two-speaker limit. These are anonymous voice clusters, not identification of real people. Numbers restart for each meeting and may be incorrect with noise, short turns, similar voices, or overlapping speech.

## One-time setup

1. Sign in to Hugging Face and accept [Community-1 model access terms](https://huggingface.co/pyannote/speaker-diarization-community-1). This is a gated model; Aleph Notes cannot accept those terms on your behalf.
2. Create a Hugging Face token with read access to that model.
3. Install the optional runtime and download weights:

```sh
cd /Users/shyalon/development/alpha-whisper
.venv/bin/python -m pip install -e './backend[speakers,test]'
.venv/bin/python scripts/setup-speakers.py
```

The script prompts for your token without echoing or saving it. It downloads model files, then verifies they load locally with network access disabled. Model files default to `~/Library/Application Support/AlephNotes/models/speaker-diarization-community-1`. Set `ALEPH_DIARIZATION_MODEL` in both setup and backend environments to override it. See [the upstream runtime setup](https://github.com/pyannote/pyannote-audio#community-1-open-source-speaker-diarization) for FFmpeg requirements if importing TorchCodec reports missing libraries. Aleph passes waveform tensors to the pipeline instead of using TorchCodec to decode recording files.

4. Restart the app/backend. **Label speakers (Speaker #1, #2, …)** defaults to on for new settings. Existing saved opt-outs are preserved; re-enable it in Settings and click Save before your next meeting if needed. Missing or unvalidated models fall back to ordinary transcription with a visible warning. A successful setup writes a local validation marker so a partial download cannot masquerade as a ready model.

The optional runtime has been installed in this workspace. Model weights still need the access terms/token step. No gated weights were downloaded or live diarization quality verified during development.

## Behavior

Transcription continues chunk by chunk during recording. Speaker labeling runs after Stop, once all chunks of that meeting have transcribed successfully. A single pass over the whole meeting keeps speaker identities consistent across chunk boundaries. Doing independent diarization per chunk would incorrectly reset the numbering.

Word timestamps split transcript rows at speaker changes. Existing segments without word timestamps use their dominant overlapping speaker. If speech cannot be matched to a turn, the UI shows Unknown speaker instead of inventing a label. Exclusive diarization assigns a word to one voice even if voices overlap.

Labels and completion state are saved in SQLite. Search results also include speaker labels. Older databases migrate automatically; previous recordings with discarded audio stay unlabeled. Settings apply only to newly created meetings.

Speaker mode writes chunks directly as lossless 16-bit FLAC and retains them until both transcription and labeling succeed, then removes them. There is no additional uncompressed WAV archive. If labeling fails, the ordinary transcript stays visible and audio is retained; use **Retry speaker labeling** after resolving the error. Pending jobs resume after restart. Deleting a meeting removes its retained audio and prevents in-flight labeling from restoring it.

This adds CPU time, disk use, and memory requirements. The PCM16 baseline at 16 kHz mono is 32,000 bytes/second: 57.6 MB/hour, 172.8 MB for 90 minutes, or 460.8 MB for four hours (decimal MB, before file headers). FLAC usually reduces speech storage, but its ratio depends on the audio and is not a fixed cap; noise can compress poorly. Existing WAV chunks remain readable and are not recompressed automatically.

The backend checks free space before recording and every half second during recording. Below the default 512 MiB reserve, it refuses a new recording or stops the active one and attempts to flush the partial chunk. A persistent warning explains the stop. Settings shows free space and the threshold. Set ALEPH_DISK_RESERVE_MB before launching to change it (minimum 64 MiB). This guard is best effort: another process can consume disk suddenly, and encoder/filesystem failures can still lose unsaved buffered audio. Failed writes remove partial files, stop recording, and report an error. No pending audio is silently deleted to reclaim space.

Disk compression does not reduce the in-memory waveform needed by the current whole-meeting diarization pass. The whole-meeting mono waveform alone is about 230 MB per hour, in addition to model and pipeline memory; four-hour/16 GB M4 Air performance is unverified. Memory pressure pauses new jobs, but does not interrupt running inference. Labels are not available live in this version.

Inference loads weights only from the configured local folder, forces Hugging Face offline mode, and disables pyannote telemetry. Setup downloads weights explicitly; meeting audio is never uploaded. Speaker labels are stored, but reusable voiceprints are not retained.

## HTTP 403 during setup

A token alone does not grant access to this gated model. Open the Community-1 model page in a browser while signed in to the account that owns your token, submit/accept its access form, and wait if approval is pending. Confirm that your token has read permission for this model (including the repository scope when using a fine-grained token). Then rerun `./scripts/setup-and-run-debug.sh`; completed downloads are reused. If HF_TOKEN is exported, the script uses it instead of prompting, so update/unset it if it belongs to another account or is outdated.

Setup checks repository access before downloading. Denied or invalid credentials produce specific instructions without exposing the token or a long traceback. To start with ordinary transcription while access is unresolved, run `./scripts/setup-and-run-debug.sh --no-speakers`. If the speaker model is unavailable, the app warns and records an ordinary transcript. Skipping setup never silently changes saved settings.
