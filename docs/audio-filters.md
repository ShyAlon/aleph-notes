# Optional audio filters and impact measurement

Settings → Transcription → Audio filters offers four independent controls, all off by default:

- Remove low rumble: second-order 80 Hz high-pass filter.
- Electrical hum removal: Off, 50 Hz or 60 Hz; a narrow notch (Q=30) at the selected fundamental. This does not remove all harmonics.
- Gentle steady-noise reduction: spectral suppression with a noise estimate from the quietest sampled frames, limited to 6 dB attenuation. This targets stationary noise, not competing voices or room echo.
- Normalize voice level: target a peak of −3 dBFS, with amplification limited to 4× (+12 dB); silence is left silent. This is peak normalization, not compression or automatic levelling of individual speakers.

Save settings before processing. Each transcription, refinement or audio-recheck call reads the saved settings once. A running call retains its selection; later calls use the latest settings, including for existing sessions and already queued jobs. Settings do not automatically rerun saved transcripts. For an A/B comparison, keep settings fixed until the entire run completes. CPU and MLX recognition use the same filters. Speaker identification, recording, playback, and merged audio export use the original audio. Original files are never overwritten. Sample count and timestamps are preserved. Filtering is bounded by the current audio chunk/window, not the session length; normalization/noise estimation operate per window.

No neural denoising model is loaded. These conventional filters need no additional model download. SciPy is an explicit backend dependency. Filters can reduce recognition accuracy; keep them off unless an A/B comparison supports enabling them.

## Measurements in the app

Existing processing audit spans record transcription/model/refinement timings, RSS, cumulative backend CPU and periodic resource heartbeats. With filters enabled, `audio.preprocess` spans also cover decoding and dependency initialization. `audit.audio_filters` records the filter version and settings, audio duration, filter-only wall and process CPU seconds, real-time factor, input/output buffer sizes and peaks, baseline RSS, sampled peak RSS and sampled RSS growth. Disabled runs emit an explicit bypass event without decoding or copying the source.

RSS is sampled every 10 ms, so brief allocation peaks may be missed. Growth is relative to an already running process and is affected by allocator reuse. CPU and RSS include other backend threads; they are not exclusive filter allocations. Cold SciPy imports count in live preprocessing but are excluded from the standalone warmed benchmark. Measurements contain no samples or transcript text.

Open logs via Settings → Diagnostics, or run from the checkout:

```sh
.venv/bin/python scripts/audit-process.py --meeting-id SESSION_ID
```

The report groups filter costs by selected settings. Operation timings are inclusive; do not add nested spans together. Filter-only time excludes decoding and recognition. Compare full transcription spans separately to see end-to-end impact.

## Repeatable cost benchmark

Use a retained mono 16 kHz FLAC/WAV chunk; Open Audio Folder locates it. This command reads at most 120 seconds, uses fresh processes for every trial, and writes a JSON report without modifying source audio or transcripts:

```sh
.venv/bin/python scripts/benchmark-audio-filters.py "/full/path/to/000000.flac" --seconds 120 --repeats 3 --output /tmp/audio-filter-report.json
```

It compares off, each filter individually, and all filters with 50 Hz hum removal. Run while other processing is idle for useful comparisons. It runs no recognizer and uses no network. The report includes every trial, median filter time, process CPU time, real-time factor (processing seconds / audio seconds), and sampled memory growth. An RTF of 0.01 means 1.2 seconds of filtering per 120 seconds of audio. An RTF below 1 means faster than real time. These measurements do not establish transcription accuracy.

## Recognition accuracy comparison

1. Choose the same short recording with clear examples of the relevant noise. Write a human-checked reference for a few representative passages, including Hebrew terminology, numbers and quiet words.
2. Keep engine, model, language, hints and lecture materials fixed. Save all filters off, then transcribe. Export that transcript before the next run.
3. Enable one filter, save, then transcribe the same session again. Prior results are archived by the existing rerun workflow; export this transcript separately.
4. Compare word/character errors against the human reference, and full transcription time/memory in the audit report. Listen to the original to resolve differences. Cleaner sound alone is not evidence of better recognition.
5. Test combinations only after individual filters help. Repeat promising configurations on several recordings before using them routinely.

Synthetic-tone tests verify rumble/notch attenuation, normalization limits, silence, source preservation and timeline preservation. They do not measure real speech recognition accuracy.
