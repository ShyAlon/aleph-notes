# Transcription

Default model: large-v3-turbo, CPU int8, four threads, one worker, beam size one, VAD enabled. Model is loaded once on first queued chunk. No inference takes place in SwiftUI. Hebrew is the default language. Empty ALEPH_LANGUAGE enables automatic detection; mixed-language quality must be evaluated with representative audio.

Normal runs set local_files_only=True. Provision weights explicitly before offline use. Missing weights or inference errors mark that chunk failed and retain its audio. POST /retry requeues failed chunks. On restart, queued chunks resume. Stop recording does not wait for the backlog; shutdown waits for the current inference call, retaining other queued chunks.

New inference is admitted using available/reclaimable memory and an estimate for the next phase; raw used-memory percentage is telemetry only. A cached model is not counted as a second model allocation. Battery below 20% while unplugged produces a warning. Memory monitoring does not cap allocations during an inference call. Sub-five-second inference on an M4 Air has not been established.

Optional speaker mode requests Whisper word timestamps, retains chunk audio, and then performs one local whole-meeting diarization pass after Stop. Normal mode avoids the word timestamp cost. See speakers.md.
