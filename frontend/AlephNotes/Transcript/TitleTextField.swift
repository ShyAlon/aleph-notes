import AppKit
import SwiftUI

/// Focus only after AppKit has attached the editor to a window. SwiftUI's live
/// refreshes must not rewrite an active field editor or move its caret.
struct TitleTextField: NSViewRepresentable {
    @Binding var text: String
    var enabled: Bool
    var onCommit: () -> Void
    var onCancel: () -> Void

    func makeNSView(context: Context) -> FocusedTitleField {
        let field = FocusedTitleField()
        field.placeholderString = "Meeting title"
        field.stringValue = text
        field.font = .systemFont(ofSize: 28, weight: .semibold)
        field.textColor = .labelColor
        field.backgroundColor = .textBackgroundColor
        field.isBezeled = true
        field.bezelStyle = .roundedBezel
        field.drawsBackground = true
        field.usesSingleLineMode = true
        field.cell?.isScrollable = true
        field.isEditable = enabled
        field.delegate = context.coordinator
        field.setContentHuggingPriority(.defaultLow, for: .horizontal)
        field.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        field.setContentCompressionResistancePriority(.required, for: .vertical)
        field.setAccessibilityLabel("Meeting title")
        field.setAccessibilityIdentifier("meeting-title-editor")
        return field
    }
    func updateNSView(_ field: FocusedTitleField, context: Context) {
        context.coordinator.parent = self
        field.isEditable = enabled
        if field.currentEditor() == nil && field.stringValue != text {
            field.stringValue = text
        }
    }
    func sizeThatFits(_ proposal: ProposedViewSize, nsView: FocusedTitleField, context: Context) -> CGSize? {
        CGSize(width: proposal.width ?? nsView.intrinsicContentSize.width, height: nsView.intrinsicContentSize.height)
    }
    func makeCoordinator() -> Coordinator { Coordinator(self) }

    final class Coordinator: NSObject, NSTextFieldDelegate {
        var parent: TitleTextField
        init(_ parent: TitleTextField) { self.parent = parent }
        func controlTextDidChange(_ notification: Notification) {
            guard let field = notification.object as? NSTextField else { return }
            parent.text = field.stringValue
        }
        func control(_ control: NSControl, textView: NSTextView, doCommandBy command: Selector) -> Bool {
            if command == #selector(NSResponder.insertNewline(_:)) {
                if parent.enabled { parent.onCommit() }
                return true
            }
            if command == #selector(NSResponder.cancelOperation(_:)) {
                if parent.enabled { parent.onCancel() }
                return true
            }
            return false
        }
    }
}

final class FocusedTitleField: NSTextField {
    private var requestedFocus = false
    override var intrinsicContentSize: NSSize {
        var size = super.intrinsicContentSize
        let font = font ?? .systemFont(ofSize:28,weight:.semibold)
        size.height = max(48,ceil(font.ascender-font.descender+font.leading)+14)
        return size
    }
    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        guard window != nil, !requestedFocus else { return }
        requestedFocus = true
        DispatchQueue.main.async { [weak self] in
            guard let self, let window = self.window else { return }
            NSApp.activate(ignoringOtherApps: true)
            window.makeKeyAndOrderFront(nil)
            if window.makeFirstResponder(self) { self.selectText(nil) }
        }
    }
}
