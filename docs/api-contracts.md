# API contracts

HTTP/1.1 JSON over data-dir/backend.sock; supplied launcher has no TCP port. Local socket access is the authorization boundary. There is no CORS or remote API.

| Method | Path | Result |
| --- | --- | --- |
| GET | /health | status, active_meeting_id, recording_error, grouped chunk counts, resources |
| GET | /devices | input device id/name/channels/sample_rate |
| GET | /meetings | meetings newest first |
| GET | /meeting/{id} | meeting, segments ordered by time, chunk statuses/errors; 404 if absent |
| PATCH | /meeting/{id} | body {"title":"New title"}; trims whitespace, 1–200 characters; updated meeting |
| DELETE | /meeting/{id} | HTTP 204; removes meeting, segments, chunks, retained audio; 409 while recording; 404 if absent |
| GET | /search?q= | matching segment rows with meeting title, limit 200 |
| POST | /start | body {"title":"Review"}; meeting, HTTP 201 |
| POST | /stop | finished meeting; queued transcription continues |
| GET | /settings | input_device, chunk_seconds, database_location |
| PUT | /settings | input_device integer/null, chunk_seconds 5–60 |
| POST | /retry | requeue all failed chunks |

409 means a conflicting recording state; 422 means invalid request; 503 means capture unavailable. FastAPI serves /openapi.json for machine-readable request validation. Times are UTC ISO strings, transcript offsets are floating point seconds. Settings and contracts are version 0.1 and may require migration in later releases.

Meeting deletion discards results from in-flight transcription. The current inference call may finish, but cannot restore deleted rows. If retained audio cannot be removed, DELETE reports 503 and leaves the meeting available for retry. Renaming is allowed during recording.

Speaker extension: PUT /settings accepts speaker_labels (default true for new settings); GET /settings adds speaker_model_available. A missing/unvalidated local speaker model falls back to an ordinary transcript with a health warning; existing explicit opt-outs are preserved. Meetings include diarization_status (disabled/pending/done/failed) and diarization_error; segments/search rows include nullable speaker. POST /retry also requeues failed speaker jobs. Old recordings default to disabled.

Storage protection: GET /health includes storage.free_bytes and storage.reserve_bytes; automatic recording stops remain visible in recording_error after capture ends. POST /start returns 507 when free space is below the configured reserve.

Manual review: GET /meeting/{id}/review returns the current job or null. POST queues a manual review (202); 409 for recording/incomplete processing/unresolved proposals, 503 for a missing local model. POST /meeting/{id}/review/cancel requests cancellation. PATCH /meeting/{id}/review/{proposal_id} accepts decision=accepted/rejected/pending (pending undoes a prior decision). Jobs expose state, phase, completed, total, message, error, analysis, proposals and audio availability. Changes to numeric facts cannot be accepted.

Audio: GET /audio/storage returns total/reclaimable bytes and per-meeting size/protection state. POST /audio/cleanup removes eligible retained audio globally; POST /meeting/{id}/audio/cleanup targets one meeting. Protected explicit targets return 409. PUT /settings adds retain_audio_for_debug (false by default); GET also returns the read-only review_model.

Health memory telemetry now includes resources.available_bytes/total_bytes, and processing.stage/paused/reason with available/required estimates when work is pending. The UI must use processing.paused rather than a raw memory-percent threshold. Review state blocked means admission failed for 30 seconds; start a new manual review to retry.

PATCH /meeting/{id}/speaker accepts {speaker: canonical label, name: display name}. Names are trimmed, limited to 120 characters, and reject control characters. Unknown meetings/speakers return 404. Using the canonical label as the name clears the alias. Segment/search responses add nullable speaker_name alongside unchanged canonical speaker.

POST /meeting/{id}/review/accept-all atomically accepts eligible pending wording changes and returns accepted_count plus review status. Blocked numeric changes, unchanged flags and cosmetic-only changes are skipped. A source-text conflict returns 409 without partial changes. Pending cosmetic-only proposals are filtered from GET review responses, including older reviews.
