import Foundation

@main
struct RotatingLogChecks {
    static func main() throws {
        let waitingA="Transcription waiting for memory: 3.7 GiB available; approximately 4.0 GiB additional headroom needed."
        let waitingB="Transcription waiting for memory: 3.9 GiB available; approximately 4.0 GiB additional headroom needed."
        precondition(Diagnostics.healthWarningIdentity(waitingA)==Diagnostics.healthWarningIdentity(waitingB))
        precondition(Diagnostics.healthWarningIdentity(waitingA) != Diagnostics.healthWarningIdentity(nil))
        precondition(Diagnostics.healthWarningIdentity("Recording failed") != Diagnostics.healthWarningIdentity(waitingA))
        if CommandLine.arguments.count == 3 && CommandLine.arguments[1] == "--write" {
            let writer = RotatingAppLog(folder: URL(fileURLWithPath: CommandLine.arguments[2]), maxBytes: 512)
            for i in 0..<100 {
                try writer.append(["event": "test.native", "index": i, "value": String(repeating: "x", count: 100)])
                Thread.sleep(forTimeInterval: 0.001)
            }
            return
        }
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: folder) }
        let writer = RotatingAppLog(folder: folder, maxBytes: 512, fileCount: 16)
        for i in 0..<200 { try writer.append(["event": "user.test", "index": i, "value": String(repeating: "x", count: 100)]) }
        let files = try FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil).filter { $0.lastPathComponent != "app.log.lock" }
        precondition(files.count == 16)
        for file in files {
            let data = try Data(contentsOf: file)
            precondition(data.count <= 512)
            for line in data.split(separator: 10) { _ = try JSONSerialization.jsonObject(with: Data(line)) }
            let attributes = try FileManager.default.attributesOfItem(atPath: file.path)
            precondition((attributes[.posixPermissions] as! NSNumber).intValue & 0o077 == 0)
        }
        try writer.append(["event": "oversized", "value": String(repeating: "x", count: 4000)])
        let last = try String(contentsOf: folder.appendingPathComponent("app.log"), encoding: .utf8)
        precondition(last.contains("log.record_truncated"))
        setenv("ALEPH_DATA_DIR", folder.path, 1)
        Diagnostics.action("privacy_check", fields: ["prompt": "private-prompt", "count": 2])
        Diagnostics.failed("search?private-query", Failure.message("private-error-body"))
        Diagnostics.flush()
        let app = try String(contentsOf: folder.appendingPathComponent("logs/app.log"), encoding: .utf8)
        precondition(app.contains("user.privacy_check") && app.contains("app.operation_failed"))
        precondition(!app.contains("private-prompt") && !app.contains("private-query") && !app.contains("private-error-body"))
        print("Rotating log checks passed: 16 files, byte limits, private permissions, and valid JSON.")
    }
}
