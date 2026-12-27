import Foundation
import Darwin

/// The backend uses the same app.log.lock and rotation protocol.
final class RotatingAppLog: @unchecked Sendable {
    let folder: URL
    let maxBytes: Int
    let fileCount: Int
    private let mutex = NSLock()
    init(folder: URL, maxBytes: Int = 2 * 1024 * 1024, fileCount: Int = 16) {
        self.folder = folder; self.maxBytes = maxBytes; self.fileCount = fileCount
    }
    func append(_ record: [String: Any]) throws {
        mutex.lock(); defer { mutex.unlock() }
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        var data = try JSONSerialization.data(withJSONObject: record, options: [.sortedKeys])
        data.append(10)
        if data.count > maxBytes {
            data = Data("{\"event\":\"log.record_truncated\",\"level\":\"WARNING\"}\n".utf8)
        }
        let lock = Darwin.open(folder.appendingPathComponent("app.log.lock").path, O_CREAT | O_RDWR, mode_t(0o600))
        guard lock >= 0 else { throw Failure.message("Cannot open log lock (errno \(errno))") }
        defer { Darwin.close(lock) }
        guard flock(lock, LOCK_EX) == 0 else { throw Failure.message("Cannot lock application log (errno \(errno))") }
        let path = folder.appendingPathComponent("app.log")
        if let attributes = try? FileManager.default.attributesOfItem(atPath: path.path),
           let size = attributes[.size] as? NSNumber, size.intValue + data.count > maxBytes {
            let last = folder.appendingPathComponent("app.log.\(fileCount-1)")
            if FileManager.default.fileExists(atPath: last.path) { try FileManager.default.removeItem(at: last) }
            if fileCount > 2 {
                for index in stride(from: fileCount-2, through: 1, by: -1) {
                    let source = folder.appendingPathComponent("app.log.\(index)")
                    if FileManager.default.fileExists(atPath: source.path) {
                        try FileManager.default.moveItem(at: source, to: folder.appendingPathComponent("app.log.\(index+1)"))
                    }
                }
            }
            try FileManager.default.moveItem(at: path, to: folder.appendingPathComponent("app.log.1"))
        }
        let fd = Darwin.open(path.path, O_CREAT | O_WRONLY | O_APPEND, mode_t(0o600))
        guard fd >= 0 else { throw Failure.message("Cannot open application log (errno \(errno))") }
        defer { Darwin.close(fd) }
        fchmod(fd, mode_t(0o600))
        try data.withUnsafeBytes { bytes in
            var written = 0
            while written < bytes.count {
                let count = Darwin.write(fd, bytes.baseAddress!.advanced(by: written), bytes.count-written)
                if count < 0 && errno == EINTR { continue }
                guard count > 0 else { throw Failure.message("Cannot append application log (errno \(errno))") }
                written += count
            }
        }
    }
}
