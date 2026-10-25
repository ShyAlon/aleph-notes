# Database

SQLite WAL, foreign keys enabled, a connection per operation, ten-second busy timeout. See backend/aleph_backend/storage/database.py for executable schema.

meetings: UUID text id, title, UTC ISO start_time and nullable end_time.
segments: integer id, meeting_id, chunk_number, fractional start_sec/end_sec, transcript. idx_meeting supports retrieval.
chunks: composite meeting_id/chunk_number key, start_sec, duration, path, queued/done/failed status and error.

Segments and done status are committed in one transaction; retries replace a chunk's segments. Search uses parameterized Unicode literal substring matching, capped at 200 results. English matching uses SQLite lower(); Hebrew does not require case folding. There is no FTS tokenizer or linguistic stemming.

Back up the data directory while the backend is stopped. Additive migrations add meetings.diarization_status/diarization_error and segments.speaker/words for optional speaker labeling. Existing recordings default to disabled; historical audio is not recreated. Database relocation is a launch-time ALEPH_DATA_DIR setting, not a live move.

Manual-review additions: meetings.retain_audio snapshots the per-recording retention preference; segments.original_transcript preserves pre-review wording. review_jobs stores one current review per meeting, phase/counts/state/context and cancellation; review_proposals stores source/proposed text, reasons, uncertainty, numeric blocking, audio hypotheses and decisions. Foreign keys cascade review data when meetings/segments are deleted.
