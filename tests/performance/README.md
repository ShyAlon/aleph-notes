# M4 Air acceptance measurements

Unverified targets: recording CPU <2%, average RAM <4 GB and peak <6 GB, chunk duration 30s, average transcription <5s, 4+ hour stability, SQLite text <500 MB per 100 hours.

Use release frontend and normal backend with pre-cached large-v3-turbo, 16 GB M4 Air, fixed macOS/power settings, and representative consented Hebrew/English audio. Record model/version, chunk decode durations, audio duration, peak RSS of both processes, CPU during capture with and without inference, battery decline, backlog and dropped audio errors. Include at least four continuous hours. Measure database separately from retained pending audio. These tests are manual because CI cannot establish hardware or real-time audio performance.
