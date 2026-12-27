# Manual transcript review

Review runs only when requested. Select a completed meeting, choose **Review**, then **Start review**. Finish transcription and speaker labeling first. A recording cannot start while a review is queued or running; cancel or finish that review first. No transcript changes are applied during scanning.

## Review provider

Open **Settings → Review** and choose Ollama, OpenAI, or DeepSeek. For Ollama, select an installed model or enter its model ID. For OpenAI or DeepSeek, enter the model ID and API key. **Test connection** sends one Hello world prompt using the current fields. **Save settings** applies the provider to reviews.

Cloud reviews send transcript excerpts and relevant context to the selected provider and may incur API charges. The connection test sends only the Hello world prompt as input text.

## Local model setup

Install/start Ollama from its official distribution if needed, then run:

```sh
./scripts/setup-review.sh
```

The script checks the service and existing model before downloading anything. Default: `gemma3:4b`, provisioned on this workspace’s Mac. Override with ALEPH_REVIEW_MODEL in both setup and backend environments. The Ollama connection uses loopback 127.0.0.1:11434, bypasses HTTP proxies, rejects cloud-tagged models, and leaves model installation to Ollama. See [Ollama structured output API](https://github.com/ollama/ollama/blob/main/docs/api.md) for the local model interface.

The former 12B default proposed the two confirmed Hebrew corrections in a narrow functional check, but used too much memory for this workflow. Review now favors the smaller 4B model and smaller requests; its accuracy can differ and all suggestions remain manually approved. Existing Whisper/diarization objects are released before review; Ollama keeps Gemma loaded between sections with a 60-second idle expiry. Review explicitly unloads it before audio rechecks and on completion, cancellation, shutdown, or failure. The idle expiry frees it after a crash. This avoids repeated loading without increasing the configured model/context size.

## Progress and phases

1. **Context & entities** — scans bounded sections, infers provisional domain/language/vocabulary, extracts candidate entities with verbatim source evidence. Inferred vocabulary is not evidence of what was said.
2. **Correction scan** — reviews sections with surrounding passages and the extracted context, proposing minimal word-level corrections. Model-generated IDs and outputs are validated. Numeric-token changes are blocked from application; large rewrites are flagged for checking.
3. **Audio recheck** — for uncertain proposals, if all meeting chunks were retained, re-transcribes a short surrounding excerpt with a larger beam. This is another recognition hypothesis, not proof. If audio is absent, the UI explicitly identifies the review as text-only. Audio rechecks do not create another audio archive.
4. **Prepare comparison** — validates the transcript has not changed and atomically saves proposals, preserving the original transcript.

The sheet shows phase number, completed section count/total, a determinate phase bar when the total is known, and a spinner while a section is running. Counts advance on real completed work, not timed fake percentages. Queuing, memory warnings, cancellation, failure, text-only results and ready-to-review states are explicit. There is no estimated completion time.

Cancel takes effect after the current model request/audio excerpt finishes. Requests have a bounded timeout. Queued cancellation is immediate. Stopping the backend saves completed sections; after restart an interrupted running review resumes automatically. Previously queued work remains queued.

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

## Small-model, piecewise review

Review defaults to gemma3:4b with num_ctx=4096. Context requests allow 768 output tokens, with one retry at 1536 if truncated; correction retains 1536 tokens to avoid clipping corrected text. Context sections contain up to twelve review units; correction sections retain four. Both keep the 1000-transcript-character cap. Individual units are at most 700 characters, split at whitespace when possible. Oversized passages are split into temporary units and corrections are merged back into one proposal for the original passage, preserving whitespace, timestamps, speaker identities, and original text.

The second scan carries a compact domain/vocabulary/entity hint object capped near 900 characters and at most two short neighboring excerpts, rather than a whole-meeting prompt. Output entity lists and explanations are bounded. Context analysis and correction still run in separate passes, one section at a time. The model is instructed directly not to propose punctuation, spacing, quote-style or capitalization-only changes; the cosmetic filter remains a fallback.

To explicitly override any previously exported large-model setting, restart with `ALEPH_REVIEW_MODEL=gemma3:4b ./scripts/run-dev.sh`. Setup is `ALEPH_REVIEW_MODEL=gemma3:4b ./scripts/setup-review.sh`. Existing larger installed models are not deleted automatically.

For recognized legal context, a short built-in Hebrew legal vocabulary supplements the model's provisional terms (e.g. evidence, witnesses, expert testimony). These are linguistic hints, not extracted facts; only verbatim source entities are treated as extraction evidence. This helped the 4B model propose the two user-confirmed corrections in a local sample check. The same configuration reported about 2.6 GiB of model allocation through Ollama during testing; that is not total process RSS or a peak-memory guarantee. Smaller-model quality remains variable, so review decisions stay manual.


### Recovery

Gemma 3 4B (`gemma3:4b`) is the default local review model. Explicit `ALEPH_REVIEW_MODEL` overrides still apply.

Review saves each completed context section, correction section, and audio recheck in SQLite. An interrupted running review resumes automatically on backend restart. Failed, memory-blocked, or cancelled reviews expose **Resume review**, preserving completed sections. Changed transcript contents or model selection invalidate saved sections and restart analysis safely. Suggestions remain unapplied until accepted.

Transcription resumes at the next unfinished audio chunk. Speaker identification saves detected speaker turns before alignment and resumes from that boundary. A stop during a Whisper or speaker-model inference call repeats that current call; these libraries do not expose internal inference checkpoints. Audio buffered before it was written to disk cannot be recovered. Failed transcription or speaker runs use the existing Retry action.


Context output requests only new important entities/vocabulary absent from a compact summary of known terms (up to four of each per call). Correction reasons are limited to eight words / 96 characters. Manual approval, numeric guards and punctuation exclusions remain in place. Old saved context sections retain their original four-unit boundaries; only unfinished units are regrouped. The new context plan is saved for subsequent resumes. Existing correction checkpoints remain compatible.

### Review All

Choose **Review All…** in the menu bar menu. It opens a dialog and creates a durable snapshot of sessions without a successfully completed (`ready`) review, following the saved sidebar order from top to bottom. A ready review counts as reviewed even when its suggestions still await manual decisions. Existing completed reviews and accepted edits are not replaced. New sessions recorded after the batch starts belong to a future batch.

The existing worker runs one session at a time. Existing queued/running reviews are followed instead of duplicated; failed runs resume their saved sections. Pending transcription/speaker labeling is allowed to finish first. A failed, cancelled, memory-blocked, or unstartable review is listed as failed and the batch continues. Recording, empty, or explicitly paused sessions are skipped with reasons. Deleted meetings are removed from queues and summaries immediately, including legacy orphan entries in paused batches. Other recording activity delays starting a review. Failures in transcription/speaker labeling are reported so those stages can be retried first.

The dialog shows overall session counts and the current session's phase/section progress. At the end it lists reviewed/failed/skipped totals and per-session messages, with links to successful suggestions. Nothing is accepted automatically. Closing the dialog leaves the queue running. Pause/Resume uses the existing processing controls and persists across restarts. Reopening Review All while a batch is active returns to that batch; invoking it after completion creates a new batch of unfinished sessions, including prior failures. No parallel model worker or second backend is created.

The next session in sidebar order takes preprocessing priority over unrelated stopped-session backlog, and its ready review takes priority over unrelated speaker work. Live recording chunks still have first priority. A paused batch displays an explicit Resume instruction; reopening it does not silently resume a user pause.


Drag sessions in the sidebar to reorder them. Order persists across restarts, and new recordings are inserted at the top. Review All and its dialog use that same order. Reordering during a batch changes the remaining review order; a review already running finishes first. The top unfinished session waits for its required transcription/speaker labeling rather than silently reviewing lower sessions first.
