import Foundation
import AppKit

/// Builds the local checkout without blocking the UI. Output stays in update.log.
enum AppUpdater {
    /// Leave the Swift task before AppKit enters its nested termination run loop.
    /// Otherwise the quit task cannot acquire MainActor to save and stop the backend.
    @MainActor static func terminateForRelaunch() {
        RunLoop.main.perform(inModes: [.common]) { NSApp.terminate(nil) }
    }

    static func elapsedText(startedAt: Date, lastOutputAt: Date?, now: Date) -> String {
        let elapsed = max(0, Int(now.timeIntervalSince(startedAt)))
        let duration = elapsed < 60 ? "\(elapsed)s" : "\(elapsed / 60)m \(elapsed % 60)s"
        if let lastOutputAt, now.timeIntervalSince(lastOutputAt) >= 90 {
            let quiet = Int(now.timeIntervalSince(lastOutputAt))
            return "Elapsed \(duration) · No new build output for \(quiet / 60)m \(quiet % 60)s. Waiting for the build tool…"
        }
        return "Elapsed \(duration) · Build output is being monitored."
    }

    struct Progress: Equatable {
        let fraction: Double
        let status: String
    }

    static func progress(log: URL) -> Progress? {
        guard let file = try? FileHandle(forReadingFrom: log) else { return nil }
        defer { try? file.close() }
        guard let end = try? file.seekToEnd() else { return nil }
        do {
            try file.seek(toOffset: end > 16_384 ? end - 16_384 : 0)
            let data = try file.readToEnd() ?? Data()
            return parseProgress(String(decoding: data, as: UTF8.self))
        } catch { return nil }
    }

    static func parseProgress(_ text: String) -> Progress? {
        for line in text.split(separator: "\n").reversed() {
            let parts = line.split(separator: " ", maxSplits: 2)
            if let range = line.range(of: #"\[([0-9]+)\s*/\s*([0-9]+)\]"#, options: .regularExpression) {
                let counts = line[range].dropFirst().dropLast().split(separator: "/").compactMap {
                    Int($0.trimmingCharacters(in: .whitespaces))
                }
                if counts.count == 2, counts[1] > 0, counts[0] <= counts[1] {
                    return Progress(fraction: 0.15 + 0.45 * Double(counts[0]) / Double(counts[1]), status: "Building app… \(counts[0]) of \(counts[1]) tasks")
                }
            }
            guard parts.count == 3, parts[0] == "ALEPH_UPDATE_STAGE",
                  let fraction = Double(parts[1]), fraction.isFinite, (0...1).contains(fraction) else { continue }
            return Progress(fraction: fraction, status: String(parts[2]))
        }
        return nil
    }

    /// Read-only check: unlike packaging, this does not stamp a new build.
    static func sourceChanged(workspace: String, runningSource: String) async -> Bool? {
        await Task.detached(priority: .utility) {
            let root = URL(fileURLWithPath: workspace, isDirectory: true)
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
            process.arguments = ["python3", root.appendingPathComponent("scripts/update-build-info.py").path, "--source"]
            process.currentDirectoryURL = root
            let output = Pipe()
            process.standardOutput = output
            process.standardError = FileHandle.nullDevice
            process.standardInput = FileHandle.nullDevice
            do { try process.run() } catch { return nil }
            let data = output.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            guard process.terminationStatus == 0,
                  let source = String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines),
                  source.count == 64, source.allSatisfy({ $0.isHexDigit }) else { return nil }
            return source != runningSource
        }.value
    }

    static func build(workspace: String, log: URL) async throws -> URL {
        try await Task.detached {
            let root = URL(fileURLWithPath: workspace, isDirectory: true)
            let script = root.appendingPathComponent("scripts/package-release.sh")
            guard FileManager.default.isExecutableFile(atPath: script.path) else {
                throw Failure.message("The checkout moved or its update script is missing.")
            }
            try FileManager.default.createDirectory(at: log.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data().write(to: log, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: log.path)
            let output = try FileHandle(forWritingTo: log)
            defer { try? output.close() }
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/bin/bash")
            process.arguments = [script.path]
            process.currentDirectoryURL = root
            var environment = ProcessInfo.processInfo.environment
            environment["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:" + (environment["PATH"] ?? "")
            environment["CLANG_MODULE_CACHE_PATH"] = root.appendingPathComponent("frontend/.build/update-clang-cache").path
            environment["SWIFTPM_MODULECACHE_OVERRIDE"] = root.appendingPathComponent("frontend/.build/update-swift-cache").path
            process.environment = environment
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = output
            process.standardError = output
            try process.run()
            process.waitUntilExit()
            guard process.terminationStatus == 0 else {
                throw Failure.message("Update build failed. Your current app is still available. See update.log in the Logs Folder.")
            }
            let app = root.appendingPathComponent("dist/Aleph Notes.app")
            guard FileManager.default.isExecutableFile(atPath: app.appendingPathComponent("Contents/MacOS/AlephNotes").path) else {
                throw Failure.message("The update did not produce an app bundle. See update.log.")
            }
            return app
        }.value
    }

    /// Wait for normal application termination before opening the replacement.
    static func relaunch(after pid: Int32, app: URL) throws -> Process {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/bash")
        process.arguments = ["-c", "while kill -0 \"$1\" 2>/dev/null; do sleep 0.25; done; exec /usr/bin/open \"$2\"", "aleph-update", String(pid), app.path]
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try process.run()
        return process
    }
}
