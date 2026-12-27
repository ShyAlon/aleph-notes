import Foundation

@main
struct ProcessingWaitChecks {
    static func main() throws {
        let now = ISO8601DateFormatter().date(from: "2026-10-28T08:00:00Z")!
        let history: [String: Any] = ["event": "audit.finished", "operation": "diarization.model_execute", "outcome": "completed", "duration_seconds": 300.0, "audio_seconds": 600.0, "session_id": "old"]
        var active: [String: Any] = ["event": "audit.heartbeat", "operation": "diarization.model_execute", "elapsed_seconds": 60.0, "audio_seconds": 1200.0, "session_id": "new", "span_id": "current", "time": "2026-10-28T08:00:00Z"]
        let estimate = ProcessingWaitEstimate.calculate(rows: [history, active], now: now)
        precondition(estimate.remaining == 360.0...840.0)
        let message = estimate.message(waitStarted: now.addingTimeInterval(-90), now: now)
        precondition(message.contains("waited 1m 30s") && message.contains("roughly 6m 0s–14m 0s"))
        precondition(ProcessingWaitEstimate.calculate(rows: [active], now: now).remaining == nil)
        active["elapsed_seconds"] = 1000.0
        let overdue = ProcessingWaitEstimate.calculate(rows: [history, active], now: now)
        precondition(overdue.overdue && overdue.remaining == nil)
        active["time"] = "2026-10-28T07:50:00Z"
        let stale = ProcessingWaitEstimate.calculate(rows: [history, active], now: now)
        precondition(stale.remaining == nil)
        precondition(stale.message(waitStarted: now, now: now).contains("last update"))
        active["time"] = "2026-10-28T08:00:00Z";active["elapsed_seconds"] = 60.0
        let progress: [String: Any] = ["event": "audit.model_progress", "session_id": "new", "span_id": "current", "model_step": "embeddings", "completed": 10.0, "total": 50.0, "step_elapsed_seconds": 20.0, "time": "2026-10-28T08:00:00Z"]
        let live = ProcessingWaitEstimate.calculate(rows: [active, progress], now: now)
        precondition(live.stage == "Speaker voice analysis" && live.remaining == 56.0...120.0)
        let finished: [String: Any] = ["event": "audit.finished", "session_id": "new", "span_id": "current"]
        precondition(ProcessingWaitEstimate.calculate(rows: [active, finished], now: now).stage == nil)
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        var file = Data("truncated entry\n".utf8)
        for row in [history, active] {
            file.append(try JSONSerialization.data(withJSONObject: row));file.append(Data("\n".utf8))
        }
        try file.write(to: folder.appendingPathComponent("audit.jsonl"))
        precondition(ProcessingWaitEstimate.load(folder: folder, now: now).remaining != nil)
        var unified = try JSONSerialization.data(withJSONObject: ["event": "user.open_window", "time": "2026-10-28T08:01:00Z", "app_session_id": "frontend"])
        unified.append(Data("\n".utf8))
        try unified.write(to: folder.appendingPathComponent("app.log"))
        precondition(ProcessingWaitEstimate.load(folder: folder, now: now).remaining != nil)
        print("Wait estimation checks passed: historical rates, batch progress, stale data, overdue work and malformed log tails.")
    }
}
