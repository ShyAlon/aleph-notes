import AppKit

/// A SwiftPM-launched executable has no app bundle declaring a foreground role.
/// Make it a regular application so its windows can receive keyboard input.
final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
    }
}
