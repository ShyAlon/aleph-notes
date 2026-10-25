# Manual transcript review

Review runs only when requested. Select a completed meeting, choose **Review**, then **Start review**. Finish transcription and speaker labeling first. A recording cannot start while a review is queued or running; cancel or finish that review first. No transcript changes are applied during scanning.

## Local model setup

Install/start Ollama from its official distribution if needed, then run:

```sh
./scripts/setup-review.sh
```

The script checks the service and existing model before downloading anything. Default: `gemma3:12b`, already installed on this workspace's Mac. Override with ALEPH_REVIEW_MODEL in both setup and backend environments. The implementation only contacts numeric loopback 127.0.0.1:11434, bypasses HTTP proxies, rejects cloud-tagged models, and never auto-downloads weights from the backend. See [Ollama structured output API](https://github.com/ollama/ollama/blob/main/docs/api.md) for the local model interface.

A live local test on the user's confirmed example proposed “לשמיעת הראיות” and “העדים” while preserving 16 and 9. That is a narrow functional check, not an accuracy benchmark. Smaller installed Qwen models were less useful on that sample. The 12B model uses substantial additional RAM; this phase may exceed the original transcription-only memory target. Existing Whisper/diarization objects are released before review; Ollama receives keep_alive=0 after each section so the model does not stay loaded between requests. Model loading can therefore add noticeable time per section.

## Progress and phases

1. **Context & entities** — scans bounded sections, infers provisional domain/language/vocabulary, extracts candidate entities with verbatim source evidence. Inferred vocabulary is not evidence of what was said.
2. **Correction scan** — reviews sections with surrounding passages and the extracted context, proposing minimal word-level corrections. Model-generated IDs and outputs are validated. Numeric-token changes are blocked from application; large rewrites are flagged for checking.
3. **Audio recheck** — for uncertain proposals, if all meeting chunks were retained, re-transcribes a short surrounding excerpt with a larger beam. This is another recognition hypothesis, not proof. If audio is absent, the UI explicitly identifies the review as text-only. Audio rechecks do not create another audio archive.
4. **Prepare comparison** — validates the transcript has not changed and atomically saves proposals, preserving the original transcript.

The sheet shows phase number, completed section count/total, a determinate phase bar when the total is known, and a spinner while a section is running. Counts advance on real completed work, not timed fake percentages. Queuing, memory warnings, cancellation, failure, text-only results and ready-to-review states are explicit. There is no estimated completion time.

Cancel takes effect after the current model request/audio excerpt finishes. Requests have a bounded timeout. Queued cancellation is immediate. Stopping the backend interrupts a running review; after restart it is marked recoverable/failed for a manual retry, rather than silently rerunning it. Previously queued work remains queued.

## Accept, reject and undo

Each result shows local clock time, original text, proposed text, reason, uncertainty, any blocked numeric change, and the optional audio hypothesis. Accept updates only that passage; Reject preserves it. Undo acceptance restores its pre-proposal text. The first original transcript is stored separately and remains accessible via the **Original** toggle; timestamps/speakers are unchanged.

Copy/ZIP export use the currently selected Original/Reviewed version and identify that version in the text header when changes exist. Pending suggestions never affect search, copy, or export. Accepted text is searchable. Resolve pending suggestions before starting another review of the same meeting. Deleting a meeting also deletes its review state/proposals; an in-flight request cannot recreate deleted data.

## Debug audio retention and cleanup

In Settings, enable **Retain audio for debugging**, then Save before starting a new recording. Default is off. This is separate from ALEPH_LOG_LEVEL. New retained recordings use mono PCM16 FLAC even when speaker labeling is off. They survive successful transcription and diarization for subsequent review. Existing recordings whose audio was deleted cannot be reconstructed.

Settings shows total retained audio, bytes per meeting, and cleanup availability. **Clean up retained audio…** is also in the menu bar menu. Cleanup asks for confirmation, removes eligible audio only, and preserves transcripts/review decisions. Recording, queued/failed transcription, pending/failed diarization, and queued/running review audio are protected. Protected files are excluded from global cleanup; explicit attempts to clean them return 409. Delete a meeting if you intend to remove both it and its recovery audio. Failed reviews preserve audio for retry. The 512 MiB low-disk safeguard still applies; retention has no unlimited-space guarantee.

Review progress is logged using phase/count/job IDs and error types/stack frame locations (without exception response bodies). Prompts, generated text, extracted entities, and correction content are not logged. They are stored locally in SQLite as part of the review.

## Memory admission and high-usage displays

A running local review model may appear as llama-server and use roughly 10 GB on this Mac. High used-memory percentage during inference is not itself an error or pause. The UI reports a memory wait only when the worker has actually withheld a new task. It shows available GiB and estimated additional headroom needed.

For review, an already resident matching Ollama model needs only incremental headroom; a cold model budget uses its installed weight size plus working headroom. Aleph releases its own Whisper/diarization caches when waiting. It never kills processes or unloads another app's models. Admission estimates are not peak-RAM guarantees.

A review that cannot be admitted within 30 seconds becomes Blocked with a concrete explanation and a manual retry action, rather than remaining queued indefinitely. Free memory or select a smaller installed model through ALEPH_REVIEW_MODEL and restart the backend before retrying. Transcripts and retained audio remain unchanged.

Changed passages show an Edited badge next to the speaker label; its tooltip provides the other wording. The badge disappears if undo restores the original text. Copy and ZIP text exports mark each changed passage as Edited, include an edited-passage count, and include its original wording beneath the reviewed text. In Original mode, exports keep the original wording and mark edited passages as original shown. Pending/rejected suggestions never receive an Edited badge.

## Bulk acceptance and wording-only review

Accept All Suggestions applies pending wording changes in one transaction, including uncertain changes that actually propose different wording. Blocked numeric changes, unchanged uncertainty flags, previously accepted/rejected decisions and cosmetic-only edits are excluded. The UI shows the eligible count and disables the button when zero. Every accepted passage keeps its original and can be undone individually. A stale/conflicting passage aborts the whole batch rather than partially applying it.

The correction prompt excludes punctuation, whitespace, quotation-style and capitalization-only polish. A deterministic Unicode-aware content filter also removes cosmetic-only proposals even if a model emits them. Word boundaries and numeric protections remain significant. Existing pending cosmetic comments are hidden without rerunning the model, and do not prevent starting a new review; historical accepted/rejected decisions remain visible. Combined wording/punctuation corrections remain eligible because they contain a substantive wording change.
