import AppKit
import SwiftUI

/// A native link so a secondary click can open settings immediately.
struct WorkspaceAudioLink: NSViewRepresentable {
    @Environment(\.isEnabled) private var isEnabled
    var help: String
    var openFolder: () -> Void
    var openRecordingSettings: () -> Void

    func makeCoordinator() -> Coordinator { Coordinator(openFolder: openFolder) }
    func makeNSView(context: Context) -> WorkspaceAudioControl {
        let button = WorkspaceAudioControl(title: "Local workspace", target: context.coordinator,
                                           action: #selector(Coordinator.clicked))
        button.isBordered = false
        button.font = .systemFont(ofSize: NSFont.smallSystemFontSize, weight: .medium)
        button.image = NSImage(systemSymbolName: "externaldrive", accessibilityDescription: nil)
        button.imagePosition = .imageLeading
        button.setAccessibilityLabel("Open audio folder")
        return button
    }
    func updateNSView(_ button: WorkspaceAudioControl, context: Context) {
        context.coordinator.openFolder = openFolder
        button.openRecordingSettings = openRecordingSettings
        button.isEnabled = isEnabled
        button.contentTintColor = NSColor(AlephTheme.accent)
        if button.toolTip != help { button.toolTip = help }
        button.setAccessibilityHelp(help)
        button.setAccessibilityCustomActions([
            NSAccessibilityCustomAction(name: "Open Recording settings") {
                guard isEnabled else { return false }
                openRecordingSettings()
                return true
            }
        ])
    }
    final class Coordinator: NSObject {
        var openFolder: () -> Void
        init(openFolder: @escaping () -> Void) { self.openFolder = openFolder }
        @objc func clicked() { openFolder() }
    }
}

final class WorkspaceAudioControl: NSButton {
    var openRecordingSettings: (() -> Void)?
    override func rightMouseDown(with event: NSEvent) {
        if isEnabled { openRecordingSettings?() }
    }
    override func mouseDown(with event: NSEvent) {
        guard isEnabled else { return }
        if event.modifierFlags.contains(.control) { openRecordingSettings?() }
        else { super.mouseDown(with: event) }
    }
    override func resetCursorRects() {
        super.resetCursorRects()
        addCursorRect(bounds, cursor: isEnabled ? .pointingHand : .arrow)
    }
}
