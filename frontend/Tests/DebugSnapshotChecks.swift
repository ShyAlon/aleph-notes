import Foundation

@main
struct DebugSnapshotChecks {
    static func main() throws {
        let rows: [[String: Any]] = [
            ["event": "audit.heartbeat", "operation": "diarization.model_execute", "session_id": "current", "span_id": "work", "time": "2026-10-28T08:00:00Z", "backend_cpu_seconds": 10.0, "backend_rss_bytes": 1_000_000_000, "system_cpu_percent": 40.0, "meeting_id": "meeting"],
            ["event": "audit.model_progress", "session_id": "current", "span_id": "work", "time": "2026-10-28T08:00:01Z", "completed": 2, "total": 10, "model_step": "embeddings", "step_elapsed_seconds": 20.0],
            ["event": "audit.heartbeat", "operation": "diarization.model_execute", "session_id": "current", "span_id": "work", "time": "2026-10-28T08:00:05Z", "backend_cpu_seconds": 35.0, "backend_rss_bytes": 2_000_000_000, "system_cpu_percent": 50.0],
            ["event": "review.failed", "level": "ERROR", "error_type": "ValueError", "prompt": "private transcript", "response": "private generated text", "traceback": "private traceback"],
            ["event": "third.party", "prompt": "private data"]
        ]
        let snapshot = DebugSnapshot.parse(rows)
        precondition(snapshot.backendCPU == 500 && snapshot.systemCPU == 50)
        precondition(snapshot.rss == 2_000_000_000 && snapshot.errors == 1)
        precondition(snapshot.progress == "embeddings · 2 / 10 batches" && snapshot.meetingID == "meeting")
        let text = snapshot.events.map(\.text).joined()
        precondition(!text.contains("private") && !text.contains("third.party"))
        precondition(text.contains("ValueError"))
        let finished: [String: Any] = ["event": "audit.finished", "session_id": "current", "span_id": "work"]
        precondition(DebugSnapshot.parse(rows + [finished]).progress == nil)
        print("Debug snapshot checks passed: CPU deltas, resource samples, progress, and content exclusion.")
    }
}
