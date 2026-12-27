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
| PUT | /settings | input_device integer/null, chunk_seconds 5–120 (default 120) |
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

POST /processing/pause marks stopped meetings with unfinished work paused; running operations yield at safe boundaries. POST /processing/resume clears those pause flags and queues paused reviews. /health includes processing_control {paused_meetings, pausing, can_pause, current_stage}. New recordings remain allowed with paused old reviews; unpaused running/queued reviews still block starting capture. Capture and new live transcription are not paused. Paused state is durable in meetings.processing_paused; review_jobs can be paused with saved checkpoints intact.

POST /reviews/batch starts or rejoins a running/paused Review All batch (202). GET /reviews/batch returns the latest batch or null, including items, overall completed/total counts, succeeded/failed/skipped counts, and current review phase counters. Batch state is running/paused/completed; item state is pending/running/succeeded/failed/skipped. A failed item does not prevent subsequent items from running. Processing pause/resume includes active batches; /health.processing_control.paused_batches exposes paused batches even when no individual session is currently paused.

PUT /meetings/order accepts {ids: [all current session IDs in desired top-to-bottom order]}. It atomically persists ranks, rejects duplicates (422), and rejects stale/missing/unknown IDs (409) without changing existing order. GET /meetings returns this order. Existing libraries migrate once from newest-first order; new sessions insert at the top.

## Lecture material context

- `GET /materials/draft` or `/materials/{meeting_id}`: document states, completed/total pages, errors/warnings, selected terms and fingerprint.
- `POST /materials/{target}?filename=lecture.pdf`: raw PDF/PPTX bytes, max 40 MiB; queued for local extraction, no multipart dependency. Draft uploads that finish after recording starts attach to that recording.
- `DELETE /material/{document_id}`: remove source and context.
- `POST /material/{document_id}/retry`: retry a failed extraction from saved pages.
- `/meeting/{id}` and `/meeting/{id}/live-transcript` accept `include_fragments=true` to show hidden isolated fragments. Search uses the grouped reading view.
- Settings `clean_fragments` defaults to true for new recordings. Legacy sessions remain unchanged unless materials are attached with cleanup enabled.

- `POST /material/{document_id}/reextract`: reread a ready/failed source with the current bilingual extractor; clears old page context and warnings and queues a fresh extraction. Queued/extracting sources return 409.

`POST /app/disconnect` flushes and stops active recording, pauses previous processing at saved boundaries, and detaches app-owned console pipes. It acknowledges recording safety without waiting for inference, and keeps `/health` and `/start` available to a reopened frontend. Repeating the request is safe. It does not terminate the backend.

`POST /backend/restart` refuses active recording (409), prevents new capture starts, and requests graceful server exit after sending its acknowledgement. In-flight processing reaches its saved boundary; queued work stays durable. The app waits for the lifetime lock to release, launches the backend, and reconnects. `/health.restart_supported` advertises host support. Settings and Debug Console expose Restart backend; a version mismatch banner also exposes it. An older app build is identified separately from an older backend build.

`POST /meeting/{id}/process?stage=transcription|accurate|speakers|review` returns 202 and a durable queue ID. Requests are accepted during another session’s inference. Only explicitly requested stages run; the queue is FIFO. `GET /processing/queue` lists status and errors; `POST /processing/queue/{id}/cancel` cancels a waiting item, rejecting an item already started. Retained audio is checked before enqueue and again at execution. Context extraction is awaited before activation. `processing_history` archives prior transcript/review/context metadata before reruns. `/health.processing_queue_supported` advertises the workflow to the app.

`POST /meeting/{id}/audio/export` accepts a native Save dialog's absolute `destination` path ending in `.flac`. It rejects active recording, destinations inside app storage, and missing or inconsistent chunks. The backend streams retained PCM16 audio into one lossless compressed mono 16 kHz FLAC, atomically replacing the destination only on success. Audio export does not require a transcript or apply filters.

Settings include `audio_filters: {rumble: false, hum_hz: 0, denoise: false, normalize: false}`. `hum_hz` accepts only 0, 50 or 60. Old settings files default to all filters off. Saved filter settings are read once at the beginning of each recognition preprocessing call; they apply to subsequent queued chunks, refinement and rechecks, including existing sessions. Originals and audio exports remain unfiltered.

`PATCH /meeting/{id}/notes` accepts `{notes: string}` (up to 20,000 characters; empty clears). Notes persist per recording and feed subsequent transcription/review context. Changing notes invalidates cached context; existing results require processing/review again. Transcript exports include notes. Audio export checks that the result is no larger than the combined source files before replacing the destination; failure preserves the previous destination.
