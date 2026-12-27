# Hebrew transcription comparison

The app now offers offline Hebrew recognition and a post-recording accurate pass; see [accurate transcription](accurate-transcription.md). This separate workflow benchmarks the original three configurations. The comparison does not replace transcripts, rename speakers, or accept review suggestions. Only model weights are downloaded; inference and audio stay local.

## Recognition hints

In Settings, fill in **Topic** and **Vocabulary**, then Save before recording. Use a short list of domain terms, names, and Hebrew/English equivalents. For example: `כימיה אי-אורגנית; ligand, ליגנד; coordination complex, קומפלקס קואורדינטיבי`.

New sessions save a snapshot of these hints for their audio chunks and later audio rechecks, so changing subjects does not alter the hints of an older session. They are not a correction of existing text. Clear them when switching subjects. Hint contents and transcript text are not written to diagnostic logs. Existing settings files remain compatible.

## Prepare a fair comparison

Quit the app and wait for its backend to exit. The comparison takes the same backend lock to prevent two local model pipelines competing for memory. A Dock launch waits until the comparison exits. Cancel with Ctrl+C; completed candidate chunks are saved and the lock is released.

From the repository:

```bash
scripts/compare-transcription.sh prepare \
  --meeting MEETING_ID --start 60 --seconds 300 \
  --folder comparisons/my-sample
```

Select 30–600 seconds of retained audio. Preparation reads a temporary copy of the database and WAL, never runs app migrations, and rejects missing audio rather than filling gaps with silence. Each output folder contains:

- `sample.flac`: the exact interval all candidates receive.
- `original.txt`: the existing transcript, possibly including words beyond the clip boundary. This is unverified and is **not** used as ground truth.
- `reference.txt`: initially empty. Listen to the clip and type the actual spoken words, including English terms.
- `vocabulary.txt`: optional short hints. All three candidates receive the same hints. Keep this file unchanged when resuming; use another output folder for another glossary experiment.

Run:

```bash
scripts/compare-transcription.sh run --folder comparisons/my-sample --download-models
```

Missing model weights download only with `--download-models`. Later offline runs can omit it. Models run in separate processes, sequentially, on CPU with int8 weights and two inference threads:

1. Current Whisper Large v3 Turbo, beam size 1.
2. Same model, beam size 5.
3. `ivrit-ai/whisper-large-v3-turbo-ct2`, beam size 5.

All use Hebrew, VAD, word timestamps, independent 30-second chunks and identical audio. This keeps the comparison focused on decoding/model choice. It does not test chunk overlap or previous-text conditioning. The Hebrew model is intended for mostly Hebrew audio; include English code-switching in the listening sample before making it the default.

Candidate `.json` files save segment times, counters, configuration fingerprints, runtime versions, cumulative inference/load times and peak process RSS after each chunk. `.txt` files hold the transcriptions. Run the same command to resume. Changed audio, model, beam, runtime, thread settings or vocabulary invalidate a checkpoint. Failed candidates stop the run with an error; rerunning skips completed candidates.

## Score and listen

Without a reference, `report.md` shows timing and memory only; it does not claim a winner. After manually checking `reference.txt` against the recording:

```bash
scripts/compare-transcription.sh score --folder comparisons/my-sample --reference-confirmed
```

The report includes word error rate (WER), ignoring punctuation, case and combining marks including Hebrew niqqud. WER is edit distance divided by reference words; it may exceed 100%. Do not treat grammar or fluency as proof of accuracy. Inspect dropped sentences, scientific terms, numbers and English words separately. Peak RSS includes each candidate process and its dependencies; model-load time can include downloads or resumed launches. Neither metric is total system memory or a reliable full-meeting ETA.

Outputs contain private audio/text, have private filesystem permissions, and are ignored by Git under `comparisons/`. Delete the comparison folder when finished; its copied sample is independent of the app's retained-audio cleanup.

The model format is documented by its authors: https://huggingface.co/ivrit-ai/whisper-large-v3-turbo-ct2
