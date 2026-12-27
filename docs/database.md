# Database

SQLite WAL, foreign keys enabled, a connection per operation, ten-second busy timeout. See backend/aleph_backend/storage/database.py for executable schema.

meetings: UUID text id, title, UTC ISO start_time and nullable end_time.
segments: integer id, meeting_id, chunk_number, fractional start_sec/end_sec, transcript. idx_meeting supports retrieval.
chunks: composite meeting_id/chunk_number key, start_sec, duration, path, queued/done/failed status and error.

Segments and done status are committed in one transaction; retries replace a chunk's segments. Search uses parameterized Unicode literal substring matching, capped at 200 results. English matching uses SQLite lower(); Hebrew does not require case folding. There is no FTS tokenizer or linguistic stemming.

Back up the data directory while the backend is stopped. Additive migrations add meetings.diarization_status/diarization_error and segments.speaker/words for optional speaker labeling. Existing recordings default to disabled; historical audio is not recreated. Database relocation is a launch-time ALEPH_DATA_DIR setting, not a live move.

Manual-review additions: meetings.retain_audio snapshots the per-recording retention preference; segments.original_transcript preserves pre-review wording. review_jobs stores one current review per meeting, phase/counts/state/context and cancellation; review_proposals stores source/proposed text, reasons, uncertainty, numeric blocking, audio hypotheses and decisions. Foreign keys cascade review data when meetings/segments are deleted.

Recovery uses `review_checkpoints` (job, phase, section, JSON result) and `diarization_checkpoints` (meeting, chunk fingerprint, detected turns). Both cascade on deletion. Review source/model snapshots invalidate incompatible results. Speaker turns are deleted in the same transaction that commits the final labels.

Review All persists orchestration in review_batches and review_batch_items. Items retain session title/ID snapshots while the meeting exists. Meeting deletion removes its batch items; status reconciliation also prunes legacy orphan entries, including paused/completed batches. Review IDs are references by value so completed summaries survive review replacement; inference results and user decisions remain in the normal review tables. Batch advancement reconciles an already-finished review after restart before moving to the next item.

On-demand processing adds `meetings.manual_processing` and `meetings.processing_requested`. New recordings retain audio and remain unrequested until explicitly queued. The first migration holds older unfinished work for explicit action. `processing_queue` stores stage, ordered insertion, queued/running/paused/done/failed/cancelled state and errors. `processing_history` stores prior meeting/context/transcript/review snapshots before reruns; deleting a meeting cascades both tables. Queue activation is serialized with recording and pause controls; model inference remains outside that service lock so further jobs can be enqueued during processing.
