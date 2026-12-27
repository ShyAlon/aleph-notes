# Offline accurate transcription

New sessions default to Hebrew-specialized recognition and an accurate pass after recording. Existing sessions keep their saved transcript and previous processing configuration; they are not automatically re-transcribed.

## Recording and processing

1. Settings → Speech recognition selects **Hebrew specialized** or **Multilingual Whisper**. Mostly-Hebrew audio with Hebrew explicitly selected uses cached `ivrit-ai/whisper-large-v3-turbo-ct2`. English and Auto use the existing multilingual Whisper model. An explicit custom `ALEPH_MODEL` overrides these built-in choices. Runtime model loads use local files only, never downloads. If weights are missing, the session displays a processing error; install them when online or select a cached model for subsequent sessions.
2. Topic and vocabulary are saved with each session and used in both live recognition and later rechecks. Each live chunk saves its selected language, so the accurate pass preserves language changes made during recording.
3. Live transcription stays at beam size 1. After Stop, the single low-priority worker processes each saved chunk at beam size 5, with word timestamps and two seconds of neighboring audio on either side. The worker uses the configured CPU thread budget (four by default) and memory admission controls. It does not run multiple ASR/speaker/review models concurrently.
4. Timestamp ownership assigns a word to the original chunk containing its midpoint. Overlapping context is not appended to the transcript; repeated words are not blindly deleted by string matching. Previous-text conditioning remains disabled to avoid propagating an incorrect earlier sentence.
5. Each chunk's accurate result, confidence flags, completion marker and original live transcript are committed in one SQLite transaction. Pausing, quitting or starting another recording yields at a chunk boundary. A stopped chunk can repeat; committed chunks do not repeat. Missing audio or inference errors leave the current chunk unchanged and retain the original live version. Retry accurate pass resumes failed work.
6. With chunk identification enabled, speaker labels arrive during recording and the accurate pass reuses their stable assignments. Otherwise, meeting-wide speaker labeling starts after the accurate pass. Manual review waits for both stages. Review All waits for both preprocessing phases. Sidebar pills show accurate-pass progress, pauses and failures.

## Comparing and reviewing

**Compare live transcript** switches between archived live recognition and the current transcript. Copy and Export ZIP use the selected version and label it in the exported text. Accepted LLM edits still retain their separate original wording.

Low recognition confidence (low average log probability, high no-speech probability, or a low-probability word) is a heuristic, not a calibrated accuracy probability. It is shown next to the passage and included in text exports. Speaker labeling preserves these flags.

Manual review rechecks uncertain edits against audio. Low-confidence ASR passages trigger rechecks even if the LLM offers no edit. Audio gaps, missing files, recheck failures or disagreement leave a **Needs listening** flag. Recheck text is displayed as another hypothesis, not proof of the spoken words. Unresolved audio passages are excluded from Accept All; users can inspect and decide individually. The Listen button plays up to 45 seconds, with a little surrounding context, entirely locally. Long passages may need multiple listening intervals.

## Storage and controls

Accurate-mode sessions keep audio as lossless FLAC for later rechecks and comparison. Overlap reads neighboring files; it does not save duplicate audio. Disk-space protection still stops recording when the configured reserve is reached. Use **Clean up retained audio** in Settings or the menu bar when finished. Cleanup is blocked while recording, accurate processing, speaker labeling or active review still needs the files. Removing audio leaves transcripts and archived live text intact but prevents later listening/rechecks.

The accurate pass can be disabled before the next session in Settings. A model comparison workflow remains available in [transcription-comparison.md](transcription-comparison.md). None of these changes claims improved accuracy without checking actual recordings; they provide stronger recognition settings, evidence and recoverable comparisons for future sessions.

## Full Hebrew Large-v3 option

Settings → Speech recognition now offers **Hebrew Large-v3 (slower, more memory)** (`hebrew_large`) for new sessions. It uses `ivrit-ai/whisper-large-v3-ct2`, the publisher's Faster-Whisper conversion of the full Hebrew model, with CPU int8 and four threads by default. Hebrew must be selected; English and Auto continue to use the multilingual model. The default for new installations and missing model preferences is Hebrew Large-v3. Saved explicit model choices remain supported. Runtime inference remains offline-only. Setup checks provision the selected model only if its weights are missing.

Full Hebrew model admission requests approximately 4 GiB additional headroom before loading and 768 MiB while resident; this is an admission estimate, not a hard runtime memory cap. Review audio verification uses generic Turbo as independent evidence for the full Hebrew model and unloads the review model first.

`scripts/compare-hebrew-large.py` compares three saved two-minute Nano samples against `comparisons/nano-ingestion`. It clones only the isolated comparison database, reads the same retained audio, and replays the Turbo run's slide hints to avoid retrieval changing with the candidate's output. It runs only the accurate recognition pass (beam 5 and ±2-second overlap), with no LLM corrections. Each sample runs in a separate process. The supervisor stops only its own comparison process if RSS exceeds 6 GiB or system-available memory falls below 768 MiB. Completed chunks remain saved. Outputs and the comparison report live in `comparisons/nano-large-v3`; real app meetings and settings are unchanged. Partial text files may include pending baseline passages until all four chunks finish; use completed reports for assessment.


## Two-minute recording chunks

New recordings default to 120-second audio chunks. Settings supports 5–120 seconds. The accurate pass still reads two seconds before and after each stored interval (124 seconds for an interior full chunk) and assigns words back to their owning interval. First/last windows are clipped to available audio; stopping early flushes the partial recording. Chunk speaker identification accepts up to two minutes rather than rejecting chunks over one minute. First live text appears only after the first chunk is saved and inference finishes.

This changes the application's recording, checkpoint and transcription-call boundaries. Whisper retains its internal approximately 30-second windows and preceding-text conditioning remains disabled. Longer application chunks alone do not establish a longer linguistic context or a quality improvement. Existing recordings retain their stored chunk layout.
