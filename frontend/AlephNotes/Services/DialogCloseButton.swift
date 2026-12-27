import AppKit
import SwiftUI

/// Uses the AppKit close control in a sheet header while keeping the sheet's
/// existing dismissal and busy-state behavior.
struct DialogCloseButton: NSViewRepresentable {
    @Environment(\.dismiss) private var dismiss
    var enabled = true

    final class Coordinator: NSObject {
        var close: (() -> Void)?

        @objc func performClose(_ sender: NSButton) {
            close?()
        }
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeNSView(context: Context) -> NSButton {
        let button = NSWindow.standardWindowButton(.closeButton, for: [.titled, .closable])
            ?? NSButton(image: NSImage(systemSymbolName: "xmark.circle", accessibilityDescription: "Close") ?? NSImage(), target: nil, action: nil)
        button.target = context.coordinator
        button.action = #selector(Coordinator.performClose(_:))
        button.setAccessibilityLabel("Close dialog")
        button.toolTip = "Close"
        button.keyEquivalent = "\u{1b}"
        return button
    }

    func updateNSView(_ button: NSButton, context: Context) {
        button.isEnabled = enabled
        context.coordinator.close = { if enabled { dismiss() } }
    }
}
