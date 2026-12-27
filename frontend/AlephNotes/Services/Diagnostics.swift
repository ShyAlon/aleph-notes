import Foundation
import OSLog

enum Diagnostics {
    static let logger = Logger(subsystem: "local.aleph.notes", category: "diagnostics")
    private static let file = RotatingAppLog(folder: folder)
    private static let queue = DispatchQueue(label: "local.aleph.notes.file-log", qos: .utility)
    private static let session = UUID().uuidString
    static var folder: URL {
        let directory = ProcessInfo.processInfo.environment["ALEPH_DATA_DIR"] ?? "~/Library/Application Support/AlephNotes"
        return URL(fileURLWithPath: (directory as NSString).expandingTildeInPath).appendingPathComponent("logs", isDirectory: true)
    }
    static func event(_ event: String, level: String = "INFO", fields: [String: Any] = [:]) {
        var record: [String: Any] = ["time": Date().ISO8601Format(), "level": level, "logger": "aleph.frontend", "event": String(event.prefix(256)), "app_session_id": session, "entry_id": UUID().uuidString]
        let allowed = Set(["method", "route", "meeting_id", "proposal_id", "decision", "count", "enabled", "language", "build", "status", "duration_ms", "error_type", "error_code", "operation", "paused", "request_id", "setting", "stream", "bytes", "busy", "backend_starting", "recording_busy", "reason"])
        for (key, value) in fields where allowed.contains(key) {
            if let text = value as? String { record[key] = String(text.prefix(512)) }
            else if let number = value as? NSNumber, number.doubleValue.isFinite { record[key] = number }
        }
        let entry = record
        queue.async {
            do { try file.append(entry) }
            catch { logger.error("log.write_failed type=\(String(reflecting: type(of: error)), privacy: .public)") }
        }
    }
    static func flush() { queue.sync {} }
    static func action(_ action: String, fields: [String: Any] = [:]) { event("user." + action, fields: fields) }
    static func healthWarningIdentity(_ message: String?) -> String? {
        guard let message else { return nil }
        // Available-memory samples fluctuate; the waiting condition is unchanged.
        if message.contains("waiting for memory:") { return message.components(separatedBy:":").first }
        return message
    }
    static func failed(_ operation: String, _ error: Error) {
        let safeOperation = String(operation.split(separator: "?").first ?? "operation")
        let level: String
        if let failure = error as? Failure, case .connection = failure { level = "WARNING" } else { level = "ERROR" }
        event("app.operation_failed", level: level, fields: ["operation": safeOperation, "error_type": String(reflecting: type(of: error)), "error_code": (error as NSError).code])
        logger.error("operation=\(safeOperation, privacy: .public) error_type=\(String(reflecting: type(of: error)), privacy: .public)")
    }
}
