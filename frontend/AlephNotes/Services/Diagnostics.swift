import Foundation
import OSLog

/// Uses macOS unified logging; request bodies, query values and transcripts are excluded.
enum Diagnostics {
    static let logger = Logger(subsystem: "local.aleph.notes", category: "diagnostics")
    static var folder: URL {
        let directory = ProcessInfo.processInfo.environment["ALEPH_DATA_DIR"] ?? "~/Library/Application Support/AlephNotes"
        return URL(fileURLWithPath: (directory as NSString).expandingTildeInPath).appendingPathComponent("logs", isDirectory: true)
    }
    static func failed(_ operation: String, _ error: Error) {
        logger.error("operation=\(operation, privacy: .public) error=\(error.localizedDescription, privacy: .public)")
    }
}
