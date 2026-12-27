# On-demand speaker identification and Only Speaker

New recordings save audio only. After transcription (and optional refinement), choose **Identify speakers… → Add to queue** from the meeting actions. Speaker identification runs in queue order and does not start automatically. The chunk-identification behavior described below remains relevant to older sessions. The default capture chunk is 120 seconds; configured chunks can be 5–120 seconds, and stopping saves the final partial chunk. Models remain local and offline.

This is delayed chunk identification, not immediate streaming recognition. The existing single low-priority worker always processes queued transcription first. When there is time, it labels one transcribed chunk. Inference is bounded to that chunk, with two CPU threads and the existing memory admission checks. ASR and speaker-model caches are released when switching between them to avoid keeping both models resident. This incurs model reload overhead. A speaker operation already running finishes or reaches a pause boundary before transcription resumes; sustained transcription load can delay labels until after recording stops.

## Stable voices

Pyannote's local speaker numbers are not reused as meeting identities. Chunk embeddings are matched against persistent, session-scoped voice anchors. A clear first sample creates Speaker #1, #2, etc.; later chunks reuse those labels even when local clustering labels change. Anchors, assignments, transcript labels and chunk completion are saved transactionally. The accurate transcription pass reuses the same assignments and commits refined text plus speaker labels together, so selecting a speaker does not break when refinement finishes.

Matching uses conservative cosine-similarity heuristics (match ≥0.75, margin ≥0.10; new voice <0.40), not calibrated identity probabilities. At least two seconds are needed for a match and three for a new anchor. Short samples, incompatible/invalid embeddings, ambiguous matches and detected overlapping voices remain unidentified. A passage without word timestamps spanning multiple voices also stays unidentified. Fixed anchors avoid progressive identity drift. Recognition can still make mistakes; this is a transcript convenience, not identity verification or guaranteed speaker isolation.

Voice anchors and turn assignments stay in the private local database. Embeddings are excluded from diagnostic logs and are deleted with the session. They are not reused between sessions.

## Selecting Only Speaker

Click a labeled speaker, then **Only this speaker**. The selection is saved with that meeting and applies immediately to:

- The displayed transcript and archived live-transcript comparison.
- Copy and ZIP text exports, which include the active filter and uncertainty markers.
- Search results and visible manual-review suggestions.
- Accept All, which changes only visible proposals.

Other confidently identified speakers are hidden. Unidentified or uncertain speech stays visible and is marked. The header shows the active selection, the number of hidden passages, and **Show all**. Clearing the filter restores every stored passage. Renaming a speaker changes the display name without changing its identity or the selection.

Original text and compressed audio are preserved; the filter does not delete audio or isolate simultaneous voices. Local playback may contain other voices. Recognition and review may still process the full underlying recording. Use retained-audio cleanup separately when finished; it is blocked while processing needs the files.

## Recovery

A completed chunk is not relabeled after restart. A paused or interrupted inference can repeat its current chunk. A failed chunk keeps its unfiltered transcript and reports an error; use Retry processing to retry failed chunks. Speaker errors do not discard the speech. After recording and accurate processing finish, a chunk-enabled session finalizes its already-stable assignments rather than renumbering speakers with a second meeting-wide clustering pass.

Existing sessions keep their previous processing configuration. They can still use Only Speaker once their existing labels are available. To use chunk identification, save Settings and start a new session. If the cached speaker model is unavailable, recording continues without labels and shows the existing setup warning; no model is downloaded at runtime.


Speaker segmentation and embedding both use batch size **4**, overriding the downloaded model configuration's value of 32 after loading. The shared adapter applies this to chunk identification and legacy whole-meeting analysis. The effective values appear in `diarization.model_load_completed` in app.log. This reduces the amount of concurrent inference work; it may lower peak workspace memory and increase processing time. Model weights, speaker-matching thresholds, CPU threads and Hebrew recognition settings are unchanged. Actual memory savings need measurement on representative sessions. Restart the backend to apply to a previously loaded model.
