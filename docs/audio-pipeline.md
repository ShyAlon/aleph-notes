# Audio pipeline

Teams / Zoom / Meet → macOS Multi-Output Device → BlackHole → PortAudio → mono buffer → PCM16 WAV → durable queue → Whisper.

Default chunks are 30 seconds at 16,000 Hz. Settings allow 5–60 seconds while idle. Partial chunks are flushed on normal stop. A device that cannot open at 16 kHz reports an error; no silent fallback or resampling occurs. Only one selected input channel is captured. Microphone plus system mixing must be configured upstream. There is no AVAudioEngine adapter in this version.

The callback queue holds at most 60 seconds. Overflow reports a visible gap error; stop recording and resolve sustained I/O pressure. Native device status warnings are also surfaced. A writer failure is shown in health and UI. A process crash can lose buffered audio and leave an orphan WAV written before its database insert; persisted queued chunks survive.

Speaker-enabled meetings write lossless PCM16 FLAC directly instead of WAV; no second audio archive is created. Existing WAVs and ordinary transcription recordings remain supported. File creation is staged through a compressed .part file, renamed before queue insertion, and cleaned up if encoding/database insertion fails. A background disk guard checks every half second, refuses starts below the reserve, and stops capture early to flush a partial chunk if space drops below the reserve (512 MiB default). Encoder failures also stop capture and surface an error.
