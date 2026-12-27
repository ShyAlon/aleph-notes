import Foundation

/// Drain backend pipes without copying arbitrary output into the action log.
final class BackendOutputCollector: @unchecked Sendable {
    private let lock = NSLock()
    private var pending = Data()
    func accept(_ data: Data, stream: String) {
        lock.lock(); defer { lock.unlock() }
        pending.append(data)
        while let newline = pending.firstIndex(of: 10) {
            let line = Data(pending[..<newline]); pending.removeSubrange(...newline)
            if let row = try? JSONSerialization.jsonObject(with: line) as? [String: Any], row["event"] != nil {
                if row["event"] as? String == "log.write_failed" {
                    Diagnostics.event("app.backend_log_failed", level: "ERROR", fields: ["error_type": row["error_type"] ?? "unknown"])
                }
                continue // structured backend records are already in app.log
            }
            let text = String(decoding: line, as: UTF8.self)
            let type: String
            if text.contains("already running") { type = "BackendAlreadyRunning" }
            else if let match = text.range(of: "^[A-Za-z_][A-Za-z0-9_.]*(Error|Exception|Warning):", options: .regularExpression) { type = String(text[match].dropLast()) }
            else { type = text.contains("Traceback") ? "Traceback" : text.contains("Warning") ? "RuntimeWarning" : "BackendOutput" }
            let level = type.hasSuffix("Error") || type.hasSuffix("Exception") ? "ERROR" : stream == "stderr" ? "WARNING" : "INFO"
            Diagnostics.event("app.backend_output", level: level, fields: ["stream": stream, "bytes": line.count, "error_type": type])
        }
        if pending.count > 65_536 {
            Diagnostics.event("app.backend_output_truncated", level: "WARNING", fields: ["bytes": pending.count])
            pending.removeAll(keepingCapacity: false)
        }
    }
}
