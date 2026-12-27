# Aleph Notes memory profile

Date: 5 November 2026. Units are GiB (1,024³ bytes) and MiB (1,024² bytes).

## Speaker batch update

After the measurements below, speaker segmentation and embedding batches were reduced from **32 to 4** in the shared model loader. This applies to both chunk and whole-meeting analysis and is logged when the model loads. The historical peaks below have **not** been remeasured with batch 4; no percentage reduction is claimed. Hebrew recognition settings are unchanged. Restart the app/backend before comparing a new test run.

## What takes the most memory?

**The inference models and their native working memory dominate.** Recording buffers and compressed audio files are much smaller contributors.

The largest Python-backend footprint found in the retained application logs was **4.14 GiB during whole-meeting speaker analysis**. The isolated full Hebrew Large-v3 comparison peaked at **3.96 GiB**. Review also loads Gemma in a **separate Ollama process**; its active RAM use is not included in either Python figure and has not been measured separately in these runs. Therefore, the evidence does not establish whether current Gemma review or speaker analysis has the largest total active footprint.

| Consumer | Evidence / size | Interpretation |
|---|---|---|
| Whole-meeting speaker analysis: pyannote, PyTorch, waveform and intermediate tensors | Backend RSS sampled at 4,449,976,320 bytes = **4.14 GiB** | Largest historical backend RSS found; includes the entire Python process, not just the speaker model. |
| Full Hebrew Large-v3 recognizer: CTranslate2 weights and inference workspace | **3.21–3.96 GiB** isolated-process high-water marks across three samples | Measured CPU int8, two threads, beam 5. These trials used 30-second application chunks with overlap; the new 120-second default has not received an isolated peak-memory benchmark. |
| Hebrew Turbo recognizer | **2.33 GiB** maximum process high-water mark in the earlier experiment | Historical comparison, not a measurement of today's full-model default. |
| Gemma review through Ollama | Active resident RAM **unmeasured**; installed `gemma3:4b` artifact is 3,350,272,403 bytes (**3.12 GiB on disk**) | Disk size is not a RAM measurement. Model weights, inference workspace and attention/context cache contribute while loaded; Apple GPU allocations also use unified memory. |
| Recording and accurate-pass raw audio | Approximately **7.32 MiB** for 120 seconds; **7.57 MiB** for a 124-second interior accurate window | Excludes temporary copies, coverage masks, features and model workspace. These buffers alone do not explain multi-GiB usage. |
| PDF extraction / OCR helper | Actual peak not measured; **768 MiB RSS termination threshold** | Separate process, bounded OCR images and one extraction worker. The threshold is a monitored guard, not a measured peak or an instantaneous hard limit. |
| SwiftUI frontend, transcript objects, SQLite and document text | Individual contributions not measured | Not identified as the main consumers by the available evidence. A long transcript or review can still allocate substantial collections. |

Do not add the backend phase peaks together: transcription, diarization and review events can describe the same resident pages at different times. Likewise, a backend RSS sample during `ollama.generate` measures Python, **not the Ollama model**.

## Evidence collected

### Historical application logs

Read the 16 retained files under `~/Library/Application Support/AlephNotes/logs/app.log*`, covering **28 October–1 November 2026 UTC**. They contained 32,769 operation-associated backend RSS records.

The highest sample was `diarization.model_execute`, **2026-10-30 00:13:32 UTC**, at 4.14 GiB. Nearly identical Python RSS appeared in the immediately following model-release and review events. This indicates that a high backend footprint can persist across a phase transition; it does not prove that all prior model objects remain live or identify which allocator retained the pages.

### Saved controlled comparisons

- [Full Large-v3 measurements](comparisons/nano-large-v3/summary.json): 3.96 GiB process high-water mark; minimum sampled system-available memory 2.57 GiB. Gemma was not run in this comparison.
- [Per-sample full-model timings and peaks](comparisons/nano-large-v3/report.md).
- [Earlier Turbo/review measurements](comparisons/nano-ingestion/findings.json): 2.33 GiB process high-water mark. Audit logging began after a resume, so its sampled extrema do not cover every original call.

These private comparison artifacts may not exist in another checkout. They describe the tested configuration, not a guaranteed limit for future recordings or every model combination.

### Current read-only snapshot

At inspection on 5 November:

- System RAM: **16 GiB**; available/reclaimable memory: approximately **3.60 GiB**.
- System memory use reported by psutil: **77.5%**; swap already in use: approximately **6.24 GiB**.
- No Aleph frontend or active backend was observed. The Python inspection process was excluded from Aleph usage.
- The idle Ollama daemon used approximately **16.7 MiB RSS**; `/api/ps` reported **no loaded models**.
- Ollama also has `gemma3:12b` installed: approximately **7.59 GiB on disk**. Installation alone does not consume that much RAM, and this snapshot does not show it running. The app's configured default review model is `gemma3:4b`.

The current system-wide RAM and swap figures cannot be attributed to Aleph, especially while it is not running. No inference was started or stopped to collect this snapshot.

## Why model memory can remain visible

The processing worker schedules heavy inference phases serially. Before chunk speaker analysis it releases Whisper; before transcription it releases a loaded speaker pipeline. Review releases backend models before text generation and requests that Ollama unload its review model before audio verification and on exit.

However, releasing model references and running `gc.collect()` does not guarantee that Python, PyTorch, CTranslate2 or system allocators immediately return every page to macOS. Imported libraries and native caches can remain resident. Ollama's own residency is controlled separately, with explicit unload requests and a 60-second idle expiry fallback.

Consequently, **one active inference model does not guarantee that only one model-sized memory footprint is resident**. Backend retained pages plus a newly loaded Ollama model are a particularly useful transition to measure next. Memory admission checks estimate headroom; they do not impose a hard total-memory cap.

Relevant implementation:

- [Recognizer loading and release](backend/aleph_backend/transcription/model_loader.py): CPU int8, one worker, lazy loading, explicit release.
- [Worker scheduling, admission and release](backend/aleph_backend/workers/transcription_worker.py).
- [Review model loading, context length and unloading](backend/aleph_backend/review/engine.py): context limit 4,096 tokens; separate Ollama process.
- [Review phase transitions](backend/aleph_backend/review/service.py).
- [Speaker model and waveform allocation](backend/aleph_backend/diarization/pipeline.py).

## How memory scales with meeting length

### Recording and recognition

Audio is mono, 16 kHz float32 in memory: `seconds × 16,000 × 4` bytes.

- 120-second recording buffer: **7.32 MiB**. Buffer concatenation temporarily holds old and new arrays; the capture queue is also bounded to 600 ordinary 0.1-second blocks, approximately **3.66 MiB** of sample data if full, excluding object overhead.
- Accurate inference reads up to 124 seconds, including two seconds on each side: **7.57 MiB** for the output audio array, approximately **1.89 MiB** for its coverage mask, plus temporary decoded chunk arrays and recognition features.
- Recognition processes bounded chunks rather than retaining the entire meeting waveform. Model workspace and per-chunk features still need measurement with the new two-minute configuration.
- FLAC retention is disk storage. Files are decoded for processing; their compressed file size does not determine the model's RAM footprint.

See [capture](backend/aleph_backend/audio/capture.py), [recording buffer](backend/aleph_backend/audio/buffer.py), [writer](backend/aleph_backend/workers/recording_worker.py), and [accurate audio windows](backend/aleph_backend/transcription/accurate.py).

### Speaker analysis

Live/chunk identification accepts a bounded two-minute waveform. The legacy whole-meeting path constructs a float32 array spanning the entire meeting: **329.6 MiB for 90 minutes**, before PyTorch inference buffers, embeddings and clustering state. Gaps are represented in that full-duration allocation too.

The speaker model and its intermediates explain much more of the observed 4.14 GiB than the raw waveform alone. Whole-meeting analysis has the greater duration-dependent risk; chunk identification avoids allocating that meeting-sized input array, although session voice anchors remain stored.

### Review, documents and UI

Review bounds individual LLM requests, but loads transcript rows, review units, checkpoints and proposals into Python collections. Those collections grow with transcript length even when the LLM context is bounded. SwiftUI also holds the selected transcript, and response decoding creates temporary copies. Their contributions have not been isolated.

Material import accepts files up to 40 MiB; uploads, hashing and JSON extraction can create temporary copies. Extracted text is limited to two million characters per document, and selected-context results have a bounded 32-entry cache. PDF OCR uses at most 1,800-pixel thumbnails with per-page autorelease pools. These are bounded per operation/document, not a global quota across all imported documents.

See [material extraction](backend/aleph_backend/materials/service.py) and [PDF helper](scripts/extract-material.swift).

The 16 × 2 MiB rotating log limit is a **disk** limit, not a reserved 32 MiB RAM allocation.

## What to measure next

The highest-value next profile is one normal session using today's **Large-v3 + 120-second chunks + chunk speaker identification + Gemma 4b review**, including the transition from speaker analysis into review and back to audio verification.

Collect simultaneously:

1. Python backend and frontend RSS, plus Ollama daemon/runner and PDF-helper process measurements.
2. Ollama `/api/ps` model name, reported size, GPU allocation and context length. These are supplementary model metrics, not a substitute for a process/physical-footprint measurement.
3. macOS system-available memory, memory pressure and swap changes, sampled at roughly one-second intervals, alongside phase/model identifiers.
4. Settled idle footprints before loading, after inference, after unloading, and after a short idle period. Compare incremental change as well as peak.

Existing audit spans sample backend RSS at phase boundaries and every ten seconds. They can miss brief spikes and do not measure the Ollama runner's full footprint. RSS, macOS Activity Monitor's Memory column and GPU/unified-memory accounting are not interchangeable; summing process RSS can also double-count shared pages.

If retained native memory is confirmed to dominate phase transitions, a separate inference subprocess per heavy phase is a strong optimization candidate: process exit reclaims its address space predictably, at the cost of model reload time. Keep bounded audio windows and measure speaker batching/context-cache allocations before sacrificing recording quality or reducing the recognizer again. These are follow-up proposals; this report changes no runtime behavior.

## Bilingual OCR update

The material helper now uses local Tesseract with compact Hebrew+English language data, one CPU thread and sequential image processing. PDF pages are OCR'd even when selectable text exists, and PowerPoint embedded raster images are also read. The existing 768 MiB OCR watchdog now counts helper and descendant OCR RSS together. This is a monitored guard rather than a measured peak. No ASR, speaker or LLM settings were changed for this update.
