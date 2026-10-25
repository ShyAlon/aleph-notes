import Foundation

/// ZIP containing one UTF-8 transcript.txt; no audio or database is exported.
enum TranscriptArchive {
    static func write(text: String, to destination: URL) throws {
        let manager = FileManager.default
        let folder = manager.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try manager.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        defer { try? manager.removeItem(at: folder) }
        let source = folder.appendingPathComponent("transcript.txt")
        try text.write(to: source, atomically: true, encoding: .utf8)
        try manager.setAttributes([.posixPermissions: 0o600], ofItemAtPath: source.path)
        let archive = folder.appendingPathComponent("transcript.zip")
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/ditto")
        process.arguments = ["-c", "-k", "--norsrc", "--noqtn", source.path, archive.path]
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try process.run()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else { throw Failure.message("Could not create transcript ZIP (exit \(process.terminationStatus))") }
        // Preserve an existing destination if archive creation fails.
        try Data(contentsOf: archive).write(to: destination, options: .atomic)
    }
}
