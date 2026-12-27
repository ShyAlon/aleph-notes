import AppKit
import SwiftUI

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    weak var model: MeetingViewModel?
    weak var pomodoro: PomodoroModel?
    var openMainWindow: (() -> Void)?
    private var backend: Process?
    private var backendPipes: [Pipe] = []
    private var startup: Task<Void, Never>?
    private var quitting = false
    private var restarting = false
    private var updateRelaunch: Process?
    private var lastUpdateCheck = Date.distantPast
    private var quitTask: Task<Void, Never>?
    private var shutdownRequested = false
    private var connectedToManagedBackend = false
    private(set) var starting = false
    private var retryAfter = Date.distantPast

    func applicationDidFinishLaunching(_ notification: Notification) {
        Diagnostics.action("app_launched", fields: ["build": BuildInfo.number])
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
        ensureBackend(force: true)
    }

    func ensureBackend(force: Bool = false) {
        guard !quitting, !restarting, !starting, force || Date() >= retryAfter else { return }
        guard let workspace = Bundle.main.object(forInfoDictionaryKey: "AlephWorkspacePath") as? String else { return }
        retryAfter = Date().addingTimeInterval(5)
        starting = true
        model?.backendStarting = true
        model?.connectionError = nil
        startup = Task {
            defer { starting = false; model?.backendStarting = false }
            do {
                let lock = Diagnostics.folder.deletingLastPathComponent().appendingPathComponent("backend.lock").path
                var launchedAt: Date?
                let waitStarted = Date()
                var estimate = ProcessingWaitEstimate()
                var estimateRead = Date.distantPast
                while true {
                    try Task.checkCancellation()
                    if let health: Health = try? await ApiClient().get("/health", timeoutSeconds: 1, reportConnectionFailures:false) {
                        connectedToManagedBackend = health.app_managed == true
                        model?.connectionError = nil
                        model?.feedback = nil
                        if let message=model?.error, ["Could not start the backend:", "Recording is unavailable while the backend reconnects.", "The backend is reconnecting."].contains(where:message.hasPrefix) { model?.error = nil }
                        return
                    }
                    try Task.checkCancellation()
                    let held = try BackendLock.isHeld(at: lock)
                    switch BackendStartupDecision.next(lockHeld: held, ownedProcessRunning: backend?.isRunning, launchedThisAttempt: launchedAt != nil) {
                    case .failedLaunch:
                        throw Failure.message("Backend exited during startup. See Debug Console.")
                    case .waitForOwner:
                        if launchedAt != nil {
                            model?.feedback = "Starting backend…"
                        } else {
                            if Date().timeIntervalSince(estimateRead) >= 10 {
                                let folder = Diagnostics.folder
                                estimate = await Task.detached { ProcessingWaitEstimate.load(folder: folder) }.value
                                estimateRead = Date()
                            }
                            model?.feedback = estimate.message(waitStarted: waitStarted)
                        }
                    case .launch:
                        closeBackendPipes()
                        backend = nil
                        model?.feedback = "Starting backend…"
                        try launchBackend(workspace: workspace)
                        launchedAt = Date()
                    case .waitForStartup:
                        model?.feedback = "Starting backend…"
                    }
                    if let launchedAt, Date().timeIntervalSince(launchedAt) > 60 {
                        throw Failure.message("Backend startup timed out. See Debug Console.")
                    }
                    try await Task.sleep(for: .seconds(1))
                }
            } catch is CancellationError {
                return
            } catch {
                retryAfter = Date().addingTimeInterval(30)
                Diagnostics.failed("launch backend", error)
                model?.error = "Could not start the backend: \(error.localizedDescription)"
            }
        }
    }

    func checkForUpdates() async {
        guard !quitting, model?.updatingApp != true, Date().timeIntervalSince(lastUpdateCheck) >= 15,
              let workspace = Bundle.main.object(forInfoDictionaryKey: "AlephWorkspacePath") as? String else { return }
        lastUpdateCheck = Date()
        if let changed = await AppUpdater.sourceChanged(workspace: workspace, runningSource: BuildInfo.source) {
            model?.sourceUpdateAvailable = changed
        }
    }

    func updateApp() {
        guard !quitting, !restarting, model?.updatingApp != true,
              let workspace = Bundle.main.object(forInfoDictionaryKey: "AlephWorkspacePath") as? String else { return }
        model?.updatingApp = true
        model?.updateProgress = 0
        model?.updateStartedAt = Date()
        model?.updateLastOutputAt = Date()
        model?.updateStatus = "Preparing update…"
        model?.error = nil
        Task {
            let log = Diagnostics.folder.appendingPathComponent("update.log")
            // Remove stale stages before the log reader starts.
            try? Data().write(to: log, options: .atomic)
            let progressTask = Task { [self] in
                while !Task.isCancelled {
                    if let progress = AppUpdater.progress(log: log) {
                        model?.updateProgress = progress.fraction
                        model?.updateStatus = progress.status
                    }
                    if let attributes = try? FileManager.default.attributesOfItem(atPath: log.path),
                       let modified = attributes[.modificationDate] as? Date {
                        model?.updateLastOutputAt = modified
                    }
                    try? await Task.sleep(for: .milliseconds(500))
                }
            }
            defer { progressTask.cancel() }
            do {
                let app = try await AppUpdater.build(workspace: workspace, log: log)
                progressTask.cancel()
                model?.updateProgress = 0.9
                model?.updateStatus = "Saving work before restarting…"
                updateRelaunch = try AppUpdater.relaunch(after: ProcessInfo.processInfo.processIdentifier, app: app)
                AppUpdater.terminateForRelaunch()
            } catch {
                model?.updatingApp = false
                Diagnostics.failed("update app", error)
                model?.error = error.localizedDescription
            }
        }
    }

    func restartBackend() {
        guard !quitting, !restarting, model?.updatingApp != true, (model?.backendStarting == true || model?.active == nil), model?.recordingBusy != true else { return }
        restarting = true
        model?.backendRestarting = true
        Task {
            defer { restarting = false; model?.backendRestarting = false }
            do {
                // A reconnect attempt must not disable its own recovery control.
                startup?.cancel()
                await startup?.value
                guard !quitting else { return }
                guard let health: Health = try? await ApiClient().get("/health",timeoutSeconds:2,reportConnectionFailures:false) else {
                    restarting = false
                    ensureBackend(force:true)
                    await waitForBackend()
                    return
                }
                guard health.active_meeting_id == nil else { throw Failure.message("Stop recording before restarting the backend.") }
                if health.restart_supported == true {
                    try await ApiClient().post("/backend/restart",[String:String]())
                } else if backend?.isRunning == true {
                    backend?.terminate() // Compatibility with older app-owned backends.
                } else {
                    throw Failure.message("This older backend does not support in-app restart. Stop its Terminal process with Control-C, then reopen the app.")
                }
                model?.error = nil
                model?.backendStarting = true
                model?.feedback = "Finishing current processing before restarting backend…"
                let lock = Diagnostics.folder.deletingLastPathComponent().appendingPathComponent("backend.lock").path
                let deadline = Date().addingTimeInterval(600)
                while try BackendLock.isHeld(at:lock) {
                    guard !quitting else { return }
                    if Date() > deadline { throw Failure.message("Backend is still finishing its current operation. It will reconnect after the saved boundary.") }
                    try await Task.sleep(for:.milliseconds(250))
                }
                restarting = false
                ensureBackend(force:true)
                await waitForBackend()
            } catch {
                model?.backendStarting = false
                model?.error = error.localizedDescription
                Diagnostics.failed("restart backend",error)
            }
        }
    }

    private func launchBackend(workspace: String) throws {
        guard FileManager.default.isExecutableFile(atPath: workspace + "/.venv/bin/python"),
              FileManager.default.fileExists(atPath: workspace + "/scripts/run-backend.sh") else {
            throw Failure.message("The local backend setup is missing or the checkout moved. See Settings → Debug Console.")
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/bash")
        process.arguments = [workspace + "/scripts/run-backend.sh"]
        process.currentDirectoryURL = URL(fileURLWithPath: workspace)
        var environment=ProcessInfo.processInfo.environment
        environment["ALEPH_APP_LAUNCHED"]="1"
        if let extractor=Bundle.main.path(forResource:"material-extractor",ofType:nil) { environment["ALEPH_DOCUMENT_EXTRACTOR"]=extractor }
        process.environment=environment
        let output = Pipe(), errors = Pipe()
        let outputCollector = BackendOutputCollector(), errorCollector = BackendOutputCollector()
        output.fileHandleForReading.readabilityHandler = { handle in
            do {
                let data = try handle.read(upToCount: 65_536) ?? Data()
                if data.isEmpty { handle.readabilityHandler = nil } else { outputCollector.accept(data, stream: "stdout") }
            } catch { handle.readabilityHandler = nil; Diagnostics.failed("backend stdout stream", error) }
        }
        errors.fileHandleForReading.readabilityHandler = { handle in
            do {
                let data = try handle.read(upToCount: 65_536) ?? Data()
                if data.isEmpty { handle.readabilityHandler = nil } else { errorCollector.accept(data, stream: "stderr") }
            } catch { handle.readabilityHandler = nil; Diagnostics.failed("backend stderr stream", error) }
        }
        process.standardOutput = output
        process.standardError = errors
        process.terminationHandler = { [weak self] _ in
            Task { @MainActor in self?.ensureBackend() }
        }
        try process.run()
        backend = process
        backendPipes = [output, errors]
        try? output.fileHandleForWriting.close()
        try? errors.fileHandleForWriting.close()
        Diagnostics.event("app.backend_started")
    }

    private func closeBackendPipes() {
        for pipe in backendPipes {
            pipe.fileHandleForReading.readabilityHandler = nil
            try? pipe.fileHandleForReading.close()
        }
        backendPipes.removeAll()
    }

    func waitForBackend() async { await startup?.value }

    func applicationDidBecomeActive(_ notification: Notification) { ensureBackend() }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        Diagnostics.action("dock_opened")
        if quitting && !shutdownRequested {
            cancelQuit()
            Diagnostics.action("quit_cancelled_by_reopen")
        }
        ensureBackend(force: true)
        openMainWindow?()
        NSApp.activate(ignoringOtherApps: true)
        return true
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if model?.updatingApp == true && updateRelaunch == nil {
            model?.showSettings = false
            openMainWindow?()
            return .terminateCancel
        }
        Diagnostics.action("quit_requested")
        if quitting { return .terminateLater }
        quitting = true
        startup?.cancel()
        let policy = QuitPolicy.next(
            ownedBackendRunning: backend?.isRunning == true || connectedToManagedBackend,
            recordingActive: model?.active != nil || model?.recordingBusy == true
        )
        quitTask = Task { [weak self] in
            guard let self else { return }
            do {
                if policy != .exitFrontend || updateRelaunch != nil { try await finishQuitting(policy) }
                await pomodoro?.shutdown()
                if updateRelaunch != nil {
                    model?.updateProgress = 1
                    model?.updateStatus = "Restarting…"
                }
                try Task.checkCancellation()
                closeBackendPipes()
                Diagnostics.event("app.quit_backend_shutdown_finished")
                Diagnostics.flush()
                NSApp.reply(toApplicationShouldTerminate: true)
            } catch is CancellationError {
                return
            } catch {
                guard quitting else { return }
                cancelQuitWithError(error.localizedDescription)
            }
        }
        return .terminateLater
    }

    private func finishQuitting(_ policy: QuitPolicy) async throws {
        let api = ApiClient()
        let lock = Diagnostics.folder.deletingLastPathComponent().appendingPathComponent("backend.lock").path
        let recordingDeadline = Date().addingTimeInterval(8)
        while model?.recordingBusy == true {
            if Date() > recordingDeadline {
                throw Failure.message("Wait for the recording control to finish, then quit again.")
            }
            try await Task.sleep(for: .milliseconds(100))
        }
        try Task.checkCancellation()
        let health: Health? = try? await api.get("/health", timeoutSeconds: 2, reportConnectionFailures: false)
        try Task.checkCancellation()
        if policy == .stopExternalRecording || (backend?.isRunning != true && health?.app_managed == false) {
            if health?.active_meeting_id != nil || (health == nil && backendLockHeld(lock)) {
                try await api.post("/stop", [String: String]())
            }
            model?.active = nil
            if updateRelaunch != nil, backendLockHeld(lock) {
                guard health?.restart_supported == true else {
                    throw Failure.message("This backend cannot update automatically. The current app is still open.")
                }
                try await api.post("/backend/restart", [String: String]())
                let deadline = Date().addingTimeInterval(600)
                while backendLockHeld(lock) {
                    if Date() > deadline { throw Failure.message("The backend is still saving work. Try the update again when processing finishes.") }
                    try await Task.sleep(for: .milliseconds(250))
                }
            }
            return
        }

        if updateRelaunch == nil && hasActiveProcessing(health) {
            switch await processingQuitChoice() {
            case .alertFirstButtonReturn:
                break
            case .alertSecondButtonReturn:
                try await finishProcessingBeforeQuit(api, lock: lock)
            default:
                cancelQuit()
                throw CancellationError()
            }
        }
        try Task.checkCancellation()
        shutdownRequested = true
        model?.feedback = "Saving work and stopping the backend…"
        if health?.app_shutdown_supported == true {
            do {
                try await api.post("/app/shutdown", [String: String]())
            } catch {
                // The listener may close before the response reaches the app.
                if backendLockHeld(lock) && backend?.isRunning == true {
                    backend?.terminate()
                } else if backendLockHeld(lock) {
                    throw error
                }
            }
        } else if backend?.isRunning == true {
            // Also handles quitting while the backend is still starting.
            backend?.terminate()
        } else if backendLockHeld(lock) {
            throw Failure.message("Could not confirm that the app-managed backend stopped.")
        }

        let shutdownDeadline = Date().addingTimeInterval(600)
        while backend?.isRunning == true || backendLockHeld(lock) {
            if Date() > shutdownDeadline {
                throw Failure.message("The backend is still saving work. The app will remain open; try again when processing finishes.")
            }
            try await Task.sleep(for: .milliseconds(250))
        }
        model?.active = nil
    }

    private func hasActiveProcessing(_ health: Health?) -> Bool {
        guard let control = health?.processing_control else {
            return model?.processingControl?.current_stage != nil
        }
        return control.current_stage != nil || control.can_pause
    }

    private func finishProcessingBeforeQuit(_ api: ApiClient, lock: String) async throws {
        let health: Health = try await api.get("/health", timeoutSeconds: 2)
        if health.active_meeting_id != nil {
            try await api.post("/stop", [String: String]())
            model?.active = nil
        }
        model?.feedback = "Waiting for processing to finish before quitting…"
        while backendLockHeld(lock) {
            let status: Health = try await api.get("/health", timeoutSeconds: 2)
            if !hasActiveProcessing(status) { return }
            try await Task.sleep(for: .seconds(1))
        }
    }

    private func processingQuitChoice() async -> NSApplication.ModalResponse {
        let alert = NSAlert()
        alert.messageText = "Processing is in progress"
        alert.informativeText = "Pause and Quit saves work at the next safe point. Finish and Quit keeps the app open until processing finishes. A recording in progress is saved before quitting."
        alert.addButton(withTitle: "Pause and Quit")
        alert.addButton(withTitle: "Finish and Quit")
        alert.addButton(withTitle: "Keep App Open").keyEquivalent = "\u{1b}"
        guard let window = NSApp.keyWindow, window.attachedSheet == nil else { return alert.runModal() }
        return await withCheckedContinuation { continuation in
            alert.beginSheetModal(for: window) { continuation.resume(returning: $0) }
        }
    }

    private func backendLockHeld(_ path: String) -> Bool {
        (try? BackendLock.isHeld(at: path)) ?? true
    }

    private func cancelQuit() {
        if updateRelaunch?.isRunning == true { updateRelaunch?.terminate() }
        updateRelaunch = nil
        model?.updatingApp = false
        quitting = false
        shutdownRequested = false
        quitTask?.cancel()
        model?.feedback = nil
        NSApp.reply(toApplicationShouldTerminate: false)
        ensureBackend(force: true)
    }

    private func cancelQuitWithError(_ message: String) {
        guard quitting else { return }
        cancelQuit()
        model?.error=message
        Diagnostics.event("app.quit_cancelled",level:"ERROR",fields:["reason":"backend_shutdown_unconfirmed"])
        let alert=NSAlert()
        alert.messageText="Could not finish quitting"
        alert.informativeText=message
        alert.alertStyle = .warning
        alert.addButton(withTitle:"OK")
        if let window=NSApp.windows.first(where: { $0.isVisible }) { alert.beginSheetModal(for:window) }
        else { alert.runModal() }
    }

}

struct AppLifecycleBridge: View {
    let delegate: AppDelegate
    @EnvironmentObject var model: MeetingViewModel
    @EnvironmentObject var pomodoro: PomodoroModel
    @Environment(\.openWindow) private var openWindow
    var body: some View {
        Color.clear.frame(width: 0, height: 0).onAppear {
            delegate.model = model
            delegate.pomodoro = pomodoro
            model.reconnectBackend = { delegate.ensureBackend() }
            model.restartBackend = { delegate.restartBackend() }
            if Bundle.main.object(forInfoDictionaryKey: "AlephWorkspacePath") is String {
                model.updateApp = { delegate.updateApp() }
            }
            model.backendStarting = delegate.starting
            delegate.openMainWindow = { openWindow(id: "transcripts") }
        }
    }
}
