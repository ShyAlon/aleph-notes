# Processing performance audit

Restart Aleph Notes to load the instrumentation. Existing completed review sections remain saved. In-flight calls finish or repeat from the last checkpoint according to the recovery rules.

While processing, run from the repository:

```bash
./scripts/audit-process.py
./scripts/audit-process.py --json > /tmp/aleph-audit-report.json
```

Narrow the report with `--review-id ID`, `--meeting-id ID`, or `--session-id ID`. Use `--log-dir PATH` for another data directory. No running app, model, network, or Python packages are needed by the report command. The JSON report contains diagnostic metadata and identifiers, with no transcript text.

All action, diagnostic, and audit events share `~/Library/Application Support/AlephNotes/logs/app.log`. To watch ongoing work:

```bash
tail -f "$HOME/Library/Application Support/AlephNotes/logs/app.log"
```

The unified application log rotates at 2 MiB with fifteen backups (16 files total; up to 32 MiB). Files are private to the user. At INFO, ordinary polling is omitted; DEBUG can include request timings. Rotation means the audit is bounded history, not a permanent record of all meetings.

## Coverage

- Recording: encoding/writing, audio duration, queue depth, compressed file size.
- Scheduling: queue counts by status, memory admission and available/required memory, model release duration.
- Transcription: chunk duration and real-time factor, lazy model loading, inference including consuming its generator, result commit.
- Speakers: model loading, waveform preparation, model execution, alignment, checkpoint reuse, meeting duration.
- Review: run/section IDs, section plan and input sizes, phase progress, saved-section hits/misses, checkpoint write duration, context/correction/audio calls, proposal assembly and final commit.
- Ollama: HTTP request wall time, model, context/output limits, keep-alive setting, prompt length, output length, completion reason; server-reported model loading, prompt evaluation, generation duration and token throughput.
- Every operation: start/finish, parent span, process-session ID, monotonic duration, outcome and error type. Operations longer than 10 seconds emit resource heartbeats with elapsed time, backend RSS/CPU seconds, system CPU/memory availability, and swap used.
- Slow database connection/transaction lifetimes (100 ms or more) are reported without SQL or bound values. This measures the entire connection scope, not exclusively lock wait or disk time.

Nested timings are **inclusive**. Do not add `review.run`, `review.section`, `ollama.generate`, and `ollama.http` together. Compare their durations to locate overhead. Real-time factor is processing seconds divided by input audio seconds; below 1 is faster than the recording. Ollama token rates exclude loading. Backend memory and CPU exclude Ollama, which runs separately; system metrics include all applications. Swap used is a capacity snapshot, not a measurement of paging rate. Heartbeats indicate that a call is still pending, not the model's internal percent completion.

An unfinished span can mean running work, a crash, or a start/finish that rotated out of retained history. Filter by session and compare its last heartbeat. A cancelled run is an unsuccessful span but preserves its saved sections. Failed chunk/speaker outcomes caught by their workers are also recorded in `app.log`; their outer span can finish normally after handling the error.

## Initial finding from the existing log (25 October 2026)

The running context phase has 131 sections. Between 14:54:05 and 15:16:33 UTC, 68 consecutive section intervals averaged **19.82 seconds** (median **18 seconds**, range **7–41 seconds**). At that average, context alone would take approximately **43 minutes**. Correction adds another pass; its duration has not been measured in this observation. These old progress timestamps include everything between section starts, not just model execution.

At the time of the baseline, every review generation set `keep_alive=0`. Repeated model loading is a candidate bottleneck, but the old logs do not contain load timings to establish its contribution. The baseline instrumentation preserved model behavior so that new `load_duration_seconds`, `prompt_eval_duration_seconds`, and `eval_duration_seconds` can distinguish reload overhead, prompt processing, and token generation before tuning. Large section count is already confirmed; report plans include segment/unit/section counts and transcript character counts.

## Reading the next run

1. Compare total model loading with generation and prompt evaluation. High loading suggests investigating model residency within the existing memory budget.
2. Compare section counts and median/P95 latency. Many small calls can dominate overall runtime even if each is responsive.
3. Compare HTTP wall time with Ollama total duration. A large gap can include server queueing/transport overhead; it does not prove which one.
4. Check heartbeat memory, swap snapshots, and admission events when latency spikes. Backend CPU is cumulative; compare successive samples. System CPU includes unrelated applications.
5. Check checkpoint hits on resume. Completed sections should be reused. Source/model changes explicitly emit checkpoint invalidation.
6. Compare transcription real-time factor and speaker substage durations. Speaker inference is a whole-meeting call; heartbeat timing exposes its duration even before it finishes.


The subsequent performance update keeps Gemma resident between sections (`keep_alive="60s"`), unloads it before audio and at run exit, batches up to twelve short context units under the unchanged 1000-character limit, and requests compact incremental context output. Audit `context_section_count` and `section_count` distinguish context and correction plans. Compare fresh-run timings with this baseline; no measured end-to-end speedup is claimed yet.
