import AppKit
import SwiftUI

/// A native target/action control with an explicit hit area and cursor.
struct RecordingButton: NSViewRepresentable {
    var title: String
    var enabled: Bool
    var recording: Bool
    var help: String
    var action: () -> Void

    func makeCoordinator() -> Coordinator { Coordinator(action: action) }
    func makeNSView(context: Context) -> RecordingControl {
        let button = RecordingControl(title: title, target: context.coordinator, action: #selector(Coordinator.clicked))
        button.bezelStyle = .rounded
        button.controlSize = .large
        button.font = .systemFont(ofSize: 13, weight: .semibold)
        button.keyEquivalent = "r"
        button.keyEquivalentModifierMask = [.command, .shift]
        button.setAccessibilityIdentifier("recording-control")
        return button
    }
    func updateNSView(_ button: RecordingControl, context: Context) {
        context.coordinator.action = action
        button.title = title
        button.isEnabled = enabled
        button.toolTip = help
        button.image = NSImage(systemSymbolName: recording ? "stop.fill" : "record.circle", accessibilityDescription: nil)
        button.imagePosition = .imageLeading
        button.bezelColor = recording ? .systemRed : NSColor(srgbRed: 0.39, green: 0.21, blue: 0.64, alpha: 1)
        button.contentTintColor = .white
        button.setAccessibilityLabel(title)
        button.window?.invalidateCursorRects(for: button)
    }
    final class Coordinator: NSObject {
        var action: () -> Void
        init(action: @escaping () -> Void) { self.action = action }
        @objc func clicked() { action() }
    }
}

final class RecordingControl: NSButton {
    override func resetCursorRects() {
        super.resetCursorRects()
        addCursorRect(bounds, cursor: isEnabled ? .pointingHand : .arrow)
    }
}
