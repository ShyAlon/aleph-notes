import AppKit

@MainActor private final class UpdateTerminationDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        fputs("Termination delegate entered.\n", stderr)
        Task { @MainActor in
            fputs("Asynchronous shutdown started.\n", stderr)
            try? await Task.sleep(for: .milliseconds(50))
            print("Update termination check passed: asynchronous save runs before automatic relaunch shutdown.")
            NSApp.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }
}

@main struct UpdateTerminationChecks {
    @MainActor static func main() {
        let app = NSApplication.shared
        let delegate = UpdateTerminationDelegate()
        app.delegate = delegate
        app.setActivationPolicy(.prohibited)
        // Reproduces the updater: completion happens in a MainActor task.
        Task { @MainActor in
            fputs("Requesting automatic termination.\n", stderr)
            AppUpdater.terminateForRelaunch()
        }
        DispatchQueue.global().asyncAfter(deadline: .now() + 8) {
            fputs("Update termination deadlocked before asynchronous save completed.\n", stderr)
            exit(1)
        }
        withExtendedLifetime(delegate) { app.run() }
    }
}
