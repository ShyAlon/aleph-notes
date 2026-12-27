# Live transcription investigation — 2026-11-05

The local app log showed 120-second chunks taking 103.3, 98.6, 176.7, 256.2, 109.1 and 113.5 seconds. Each successful chunk also incurred a ten-second worker cooldown. The first saved chunk waited 214 seconds for memory admission (the full Hebrew model requires 4 GiB available before loading). Initial model loading took five seconds; subsequent model-load spans reused the loaded model. These observations distinguish initial admission delay, inference cost, and avoidable scheduling latency.

Queued transcription now bypasses cooldown, including cooldown left by live speaker work. Speaker operations retain cooperative rests, and existing CPU and memory admission checks remain. Live and accurate inference default to four CPU threads instead of two; an explicit `ALEPH_TRANSCRIPTION_THREADS` value still overrides the default. Word timestamps, the selected recognition model, and decoding settings remain intact.

A local, sequential benchmark used the first 20 seconds of retained chunk 3 from the affected session, the cached full Hebrew Large-v3 model, CPU int8, beam size 1, Hebrew, VAD, no previous-text conditioning, and no material prompt. Model load time was excluded. No transcript text was exported or logged.

| Threads | Word timestamps | Seconds to process 20 seconds |
| --- | --- | --- |
| 2 | Yes | 43.468 |
| 2 | No | 38.285 |
| 4 | Yes | 27.324 |
| 4 | No | 19.606 |

This is one short sample, with sequential runs and varying system load, not an accuracy evaluation or a guarantee of real-time performance. Four threads reduced measured timestamped inference time by 37%; timestamps remain enabled where speaker alignment needs them. Full-model inference can still exceed the incoming audio rate. The conservative 4 GiB admission threshold remains unchanged.

`audit.transcription_options` records the actual model, thread count, word-timestamp setting and beam size. `audit.transcription_throughput` records per-chunk elapsed time, real-time factor and remaining queued audio within that meeting. A factor greater than 1 indicates slower-than-real-time inference. Queue counts exclude the completed chunk. Existing inference spans and memory-admission events remain available.

Changes apply when the updated backend starts; a backend already recording is not restarted or modified in place. Explicit environment overrides take precedence over the new default.
