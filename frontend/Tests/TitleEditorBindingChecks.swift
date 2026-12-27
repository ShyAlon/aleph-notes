import AppKit
import SwiftUI

/// Non-interactive unit checks: no window, keyboard events, or real meetings.
@MainActor func runTitleEditorBindingChecks() throws {
    let native = FocusedTitleField()
    native.font = .systemFont(ofSize:28,weight:.semibold)
    try check(native.intrinsicContentSize.height >= ceil(native.font!.ascender-native.font!.descender+native.font!.leading)+14,
              "Large title text must have room for ascenders, descenders and bezel padding")
    var draft = "Original"
    var commits = 0
    var cancellations = 0
    let binding = Binding<String>(get: { draft }, set: { draft = $0 })
    var representable = TitleTextField(text: binding, enabled: true,
        onCommit: { commits += 1 }, onCancel: { cancellations += 1 })
    let coordinator = representable.makeCoordinator()
    let field = NSTextField()
    field.stringValue = "כותרת חדשה"
    coordinator.controlTextDidChange(Notification(name: NSControl.textDidChangeNotification, object: field))
    try check(draft == "כותרת חדשה", "Native editor changes must reach the model")
    let editor = NSTextView()
    try check(coordinator.control(field, textView: editor, doCommandBy: #selector(NSResponder.insertNewline(_:))), "Enter handled")
    try check(commits == 1, "Enter commits exactly once")
    try check(coordinator.control(field, textView: editor, doCommandBy: #selector(NSResponder.cancelOperation(_:))), "Escape handled")
    try check(cancellations == 1, "Escape cancels exactly once")
    try check(!coordinator.control(field, textView: editor, doCommandBy: #selector(NSResponder.moveLeft(_:))), "Ordinary editing commands must reach the native field")
    representable.enabled = false
    coordinator.parent = representable
    _ = coordinator.control(field, textView: editor, doCommandBy: #selector(NSResponder.insertNewline(_:)))
    _ = coordinator.control(field, textView: editor, doCommandBy: #selector(NSResponder.cancelOperation(_:)))
    try check(commits == 1 && cancellations == 1, "Saving state must prevent duplicate commit/cancel")
    print("Title editor binding and command checks passed.")
}
