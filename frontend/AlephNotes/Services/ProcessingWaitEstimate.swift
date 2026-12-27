import Foundation

struct ProcessingWaitEstimate: Sendable {
    var stage: String?
    var elapsed: Double?
    var remaining: ClosedRange<Double>?
    var lastUpdate: Date?
    var overdue = false

    func message(waitStarted: Date, now: Date = Date()) -> String {
        let waited = Self.duration(now.timeIntervalSince(waitStarted))
        let prefix = "Waiting for previous processing · waited \(waited)"
        guard let stage else { return prefix + " · estimating remaining time…" }
        if let lastUpdate, now.timeIntervalSince(lastUpdate) > 35 {
            return prefix + " · \(stage) · last update \(Self.duration(now.timeIntervalSince(lastUpdate))) ago; estimate unavailable"
        }
        if overdue { return prefix + " · \(stage) is taking longer than previous runs; recalculating…" }
        if let remaining {
            let age = max(0, now.timeIntervalSince(lastUpdate ?? now))
            let lower = max(0, remaining.lowerBound - age)
            let upper = max(0, remaining.upperBound - age)
            if upper <= 0 { return prefix + " · \(stage) · recalculating remaining time…" }
            return prefix + " · \(stage) · roughly \(Self.duration(lower))–\(Self.duration(upper)) left in this stage"
        }
        return prefix + " · \(stage) · no comparable timing history yet"
    }

    static func duration(_ seconds: Double) -> String {
        let seconds = max(0, Int(seconds))
        if seconds < 60 { return "\(seconds)s" }
        if seconds < 3600 { return "\(seconds / 60)m \(seconds % 60)s" }
        return "\(seconds / 3600)h \((seconds % 3600) / 60)m"
    }

    static func load(folder: URL, now: Date = Date()) -> ProcessingWaitEstimate {
        var rows: [[String: Any]] = []
        // Bounded tail reads keep waiting cheap even with a full audit archive.
        for name in (["audit.jsonl"] + (1...7).map { "audit.jsonl.\($0)" }).reversed() + (["app.log"] + (1...15).map { "app.log.\($0)" }).reversed() {
            guard let file = try? FileHandle(forReadingFrom: folder.appendingPathComponent(name)) else { continue }
            defer { try? file.close() }
            guard let end = try? file.seekToEnd() else { continue }
            let start = end > 262_144 ? end - 262_144 : 0
            guard (try? file.seek(toOffset: start)) != nil,
                  let bytes = try? file.readToEnd(), !bytes.isEmpty else { continue }
            let text = String(decoding: bytes, as: UTF8.self)
            let lines = text.split(separator: "\n", omittingEmptySubsequences: true)
            for line in start > 0 ? lines.dropFirst() : lines[...] {
                if let row = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any] { rows.append(row) }
            }
        }
        rows.sort { ($0["time"] as? String ?? "") < ($1["time"] as? String ?? "") }
        return calculate(rows: rows.filter { ($0["event"] as? String)?.hasPrefix("audit.") == true }, now: now)
    }

    static func calculate(rows: [[String: Any]], now: Date) -> ProcessingWaitEstimate {
        guard let session = rows.last(where: { $0["session_id"] != nil })?["session_id"] as? String else { return .init() }
        let finished = Set(rows.filter { $0["event"] as? String == "audit.finished" && $0["session_id"] as? String == session }.compactMap { $0["span_id"] as? String })
        let names = ["diarization.model_execute": "Speaker labeling", "diarization.audio_prepare": "Preparing audio", "review.section": "Review section", "transcription.chunk": "Transcription", "diarization.alignment": "Speaker alignment"]
        guard let active = rows.last(where: { row in
            guard row["session_id"] as? String == session, let operation = row["operation"] as? String,
                  names[operation] != nil, let span = row["span_id"] as? String, !finished.contains(span) else { return false }
            return row["event"] as? String == "audit.heartbeat" || row["event"] as? String == "audit.started"
        }), let operation = active["operation"] as? String else { return .init() }
        let formatter = ISO8601DateFormatter()
        let updated = (active["time"] as? String).flatMap { formatter.date(from: $0) }
        let elapsed = (active["elapsed_seconds"] as? Double ?? 0) + max(0, now.timeIntervalSince(updated ?? now))
        let audio = active["audio_seconds"] as? Double
        let phase = active["phase"] as? String
        var base = ProcessingWaitEstimate(stage: names[operation], elapsed: elapsed, lastUpdate: updated)
        if let updated, now.timeIntervalSince(updated) > 35 { return base }
        if operation == "diarization.model_execute", let span = active["span_id"] as? String,
           let progress = rows.last(where: { $0["session_id"] as? String == session && $0["span_id"] as? String == span && ["audit.model_progress", "audit.model_stage"].contains($0["event"] as? String ?? "") }),
           let step = progress["model_step"] as? String {
            let stepNames = ["segmentation": "Speaker detection", "embeddings": "Speaker voice analysis", "speaker_counting": "Counting speakers", "discrete_diarization": "Finalizing speaker labels"]
            base.stage = stepNames[step] ?? "Speaker labeling"
            if let completed = progress["completed"] as? Double, let total = progress["total"] as? Double,
               let stepElapsed = progress["step_elapsed_seconds"] as? Double, completed >= 2, completed < total, stepElapsed >= 2 {
                let remaining = stepElapsed / completed * (total-completed)
                let progressTime = (progress["time"] as? String).flatMap { formatter.date(from: $0) }
                if let progressTime, now.timeIntervalSince(progressTime) <= 35 {
                    base.remaining = (remaining * 0.7)...(remaining * 1.5)
                    base.lastUpdate = progressTime
                    return base
                }
            }
        }
        let samples: [Double] = rows.compactMap { row in
            guard row["event"] as? String == "audit.finished", row["outcome"] as? String == "completed",
                  row["operation"] as? String == operation, row["phase"] as? String == phase,
                  let duration = row["duration_seconds"] as? Double, duration > 0 else { return nil }
            if let model = active["model"] as? String, let previous = row["model"] as? String, model != previous { return nil }
            if let audio, audio > 0 {
                guard let previousAudio = row["audio_seconds"] as? Double, previousAudio > 0 else { return nil }
                return duration / previousAudio * audio
            }
            // Section timings can vary widely; never compare checkpoint hits
            // or tiny plan/source sections with actual inference calls.
            guard operation == "review.section", ["context", "correction", "audio"].contains(phase ?? ""), duration >= 1 else { return nil }
            return duration
        }.sorted()
        var result = base
        result.stage = names[operation]
        guard !samples.isEmpty else { return result }
        let middle = samples.count / 2
        let median = samples.count % 2 == 0 ? (samples[middle-1] + samples[middle]) / 2 : samples[middle]
        // A broad historical range, not a claimed model completion percentage.
        let lower = min(samples.first!, median * 0.7)
        let upper = max(samples.last!, median * 1.5)
        if elapsed >= upper { result.overdue = true; return result }
        result.remaining = max(0, lower - elapsed)...max(0, upper - elapsed)
        result.lastUpdate = now
        return result
    }
}
