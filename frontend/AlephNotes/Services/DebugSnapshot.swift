import Foundation

struct DebugEvent: Identifiable, Sendable {
    let id: String
    let time: Date?
    let level: String
    let event: String
    let details: String
    var text: String { "[\(level)] \(event)" + (details.isEmpty ? "" : " · \(details)") }
}

struct DebugSnapshot: Sendable {
    var events: [DebugEvent] = []
    var estimate = ProcessingWaitEstimate()
    var backendCPU: Double?
    var systemCPU: Double?
    var rss: Int64?
    var updated: Date?
    var progress: String?
    var meetingID: String?
    var queue: String?
    var errors = 0

    static func load(folder: URL) -> DebugSnapshot {
        var rows: [[String: Any]] = []
        for name in ["audit.jsonl.1", "audit.jsonl", "backend.log", "app.log.1", "app.log"] {
            guard let file = try? FileHandle(forReadingFrom: folder.appendingPathComponent(name)) else { continue }
            defer { try? file.close() }
            guard let end = try? file.seekToEnd() else { continue }
            let start = end > 131_072 ? end - 131_072 : 0
            guard (try? file.seek(toOffset: start)) != nil, let bytes = try? file.read(upToCount: 131_072) else { continue }
            let lines = String(decoding: bytes, as: UTF8.self).split(separator: "\n")
            for line in start > 0 ? lines.dropFirst() : lines[...] {
                guard let row = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any] else { continue }
                if name == "backend.log", (row["event"] as? String)?.hasPrefix("audit.") == true { continue }
                rows.append(row)
            }
        }
        rows.sort { ($0["time"] as? String ?? "") < ($1["time"] as? String ?? "") }
        return parse(rows)
    }

    static func parse(_ rows: [[String: Any]]) -> DebugSnapshot {
        let formatter = ISO8601DateFormatter()
        func date(_ row: [String: Any]) -> Date? { (row["time"] as? String).flatMap { formatter.date(from: $0) } }
        var snapshot = DebugSnapshot()
        let audit = rows.filter { ($0["event"] as? String)?.hasPrefix("audit.") == true }
        snapshot.estimate = ProcessingWaitEstimate.calculate(rows: audit, now: Date())
        let latestSession = audit.last(where: { $0["session_id"] != nil })?["session_id"] as? String
        let samples = audit.filter { $0["session_id"] as? String == latestSession && $0["backend_cpu_seconds"] != nil }
        if let last = samples.last {
            snapshot.updated = date(last)
            snapshot.systemCPU = last["system_cpu_percent"] as? Double
            snapshot.rss = (last["backend_rss_bytes"] as? NSNumber)?.int64Value
            if let end = date(last), let cpu = last["backend_cpu_seconds"] as? Double,
               let previous = samples.reversed().first(where: { row in
                   guard let start = date(row) else { return false }
                   return end.timeIntervalSince(start) >= 2
               }), let start = date(previous), let previousCPU = previous["backend_cpu_seconds"] as? Double, cpu >= previousCPU {
                snapshot.backendCPU = (cpu - previousCPU) / end.timeIntervalSince(start) * 100
            }
        }
        let finished = Set(audit.filter { $0["event"] as? String == "audit.finished" && $0["session_id"] as? String == latestSession }.compactMap { $0["span_id"] as? String })
        snapshot.meetingID = audit.last(where: { row in
            row["session_id"] as? String == latestSession && row["meeting_id"] != nil && !finished.contains(row["span_id"] as? String ?? "") && ["audit.started", "audit.heartbeat"].contains(row["event"] as? String ?? "")
        })?["meeting_id"] as? String
        if let queue = audit.last(where: { $0["event"] as? String == "audit.queue" && $0["session_id"] as? String == latestSession }) {
            snapshot.queue = ["chunks", "reviews"].compactMap { key -> String? in
                guard let counts = queue[key] as? [[String: Any]] else { return nil }
                return key + ": " + counts.map { "\($0["status"] ?? $0["state"] ?? "?")=\($0["count"] ?? 0)" }.joined(separator: ", ")
            }.joined(separator: " · ")
        }
        if let progress = audit.last(where: { row in
            row["session_id"] as? String == latestSession && row["event"] as? String == "audit.model_progress" && !finished.contains(row["span_id"] as? String ?? "")
        }), let completed = progress["completed"] as? Int, let total = progress["total"] as? Int {
            snapshot.progress = "\(progress["model_step"] as? String ?? "Model") · \(completed) / \(total) batches"
        }
        // Whitelist metadata: never display prompts, transcripts, response bodies,
        // meeting titles, unrestricted exception messages, or traceback contents.
        let keys = ["chunk_number", "meeting_id", "batch_id", "review_id", "request_id", "section", "route", "method", "backend_rss_bytes", "backend_cpu_seconds", "system_cpu_percent", "device", "operation", "phase", "model_step", "model", "stage", "completed", "total", "duration_seconds", "elapsed_seconds", "step_elapsed_seconds", "cpu_threads", "error_type", "warning_type", "error_hint", "status", "outcome", "cache_hit", "eval_tokens_per_second", "load_duration_seconds", "prompt_eval_count", "eval_count", "rest_seconds", "paused", "required_bytes", "available_bytes"]
        let prefixes = ["audit.", "service.", "recording.", "transcription.", "diarization.", "review.", "processing.", "model.", "audio.", "api.", "socket.", "settings.", "app.", "user.", "runtime.", "log."]
        var seen = Set<String>()
        for row in rows.suffix(400) {
            guard let event = row["event"] as? String, prefixes.contains(where: { event.hasPrefix($0) }) else { continue }
            let level = row["level"] as? String ?? "INFO"
            var details = keys.compactMap { key -> String? in
                guard let value = row[key] else { return nil }
                return "\(key)=\(String(describing: value).prefix(160))"
            }
            if row["traceback"] != nil, row["error_type"] == nil { details.append("stack locations available in app.log") }
            if level == "ERROR" || level == "CRITICAL" { snapshot.errors += 1 }
            let text = details.joined(separator: " · ")
            let id = (row["entry_id"] as? String) ?? "\(row["time"] ?? "")|\(row["span_id"] ?? "")|\(event)|\(text)"
            if !seen.insert(id).inserted { continue }
            snapshot.events.append(DebugEvent(id: id, time: date(row), level: level, event: event, details: text))
        }
        return snapshot
    }
}
