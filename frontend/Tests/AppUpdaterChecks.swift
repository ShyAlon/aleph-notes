import Foundation

@main struct AppUpdaterChecks {
    static func main() async throws {
        let manager = FileManager.default
        let root = manager.temporaryDirectory.appendingPathComponent("update checks 'quoted' " + UUID().uuidString)
        defer { try? manager.removeItem(at: root) }
        let script = root.appendingPathComponent("scripts/package-release.sh")
        let log = root.appendingPathComponent("logs/update.log")
        try manager.createDirectory(at: script.deletingLastPathComponent(), withIntermediateDirectories: true)
        try "#!/bin/bash\necho deliberate-build-failure\nexit 7\n".write(to: script, atomically: true, encoding: .utf8)
        try manager.setAttributes([.posixPermissions: 0o700], ofItemAtPath: script.path)
        do {
            _ = try await AppUpdater.build(workspace: root.path, log: log)
            fatalError("Failed build must not return a replacement")
        } catch {
            guard error.localizedDescription.contains("Update build failed") else { throw error }
        }
        guard try String(contentsOf: log, encoding: .utf8).contains("deliberate-build-failure") else {
            fatalError("Build output must be available in the log")
        }
        try "#!/bin/bash\nmkdir -p 'dist/Aleph Notes.app/Contents/MacOS'\nprintf '#!/bin/bash\\n' > 'dist/Aleph Notes.app/Contents/MacOS/AlephNotes'\nchmod +x 'dist/Aleph Notes.app/Contents/MacOS/AlephNotes'\necho built\n".write(to: script, atomically: true, encoding: .utf8)
        let app = try await AppUpdater.build(workspace: root.path, log: log)
        guard app == root.appendingPathComponent("dist/Aleph Notes.app"),
              try String(contentsOf: log, encoding: .utf8) == "built\n" else {
            fatalError("Successful builds return the replacement and reset the log")
        }
        guard AppUpdater.parseProgress("noise\nALEPH_UPDATE_STAGE 0.15 Building app…\n[10 / 20]\n") == .init(fraction: 0.375, status: "Building app… 10 of 20 tasks"),
              AppUpdater.parseProgress("ALEPH_UPDATE_STAGE 0.60 Building document tools…\n") == .init(fraction: 0.6, status: "Building document tools…"),
              AppUpdater.parseProgress("ALEPH_UPDATE_STAGE nan broken\nALEPH_UPDATE_STAGE 2 broken") == nil else {
            fatalError("Progress must follow actual build stages and compiler task counts")
        }
        try "ALEPH_UPDATE_STAGE 0.75 Packaging app\n".write(to: log, atomically: true, encoding: .utf8)
        guard AppUpdater.progress(log: log)?.fraction == 0.75 else { fatalError("Read live log progress") }
        let now = Date(timeIntervalSince1970: 1000)
        guard AppUpdater.elapsedText(startedAt: now.addingTimeInterval(-125), lastOutputAt: now, now: now).contains("2m 5s"),
              AppUpdater.elapsedText(startedAt: now.addingTimeInterval(-200), lastOutputAt: now.addingTimeInterval(-100), now: now).contains("No new build output") else {
            fatalError("Quiet builds must show elapsed time and lack of new output")
        }
        let stamp = root.appendingPathComponent("scripts/update-build-info.py")
        let fingerprint = String(repeating: "a", count: 64)
        try "print('\(fingerprint)')\n".write(to: stamp, atomically: true, encoding: .utf8)
        let unchanged = await AppUpdater.sourceChanged(workspace: root.path, runningSource: fingerprint)
        let changed = await AppUpdater.sourceChanged(workspace: root.path, runningSource: String(repeating: "b", count: 64))
        guard unchanged == false, changed == true else { fatalError("Compare running and local sources") }
        try "print('invalid')\n".write(to: stamp, atomically: true, encoding: .utf8)
        let invalid = await AppUpdater.sourceChanged(workspace: root.path, runningSource: fingerprint)
        guard invalid == nil else { fatalError("Failed checks must not claim an update") }
        try manager.removeItem(at: script)
        do {
            _ = try await AppUpdater.build(workspace: root.path, log: log)
            fatalError("Missing checkout must fail")
        } catch {
            guard error.localizedDescription.contains("checkout moved") else { throw error }
        }
        print("App updater checks passed: build failures, source detection, progress, quiet builds, and quoted paths.")
    }
}
