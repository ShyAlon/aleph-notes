import AppKit
import SwiftUI

/// Keep the hosting view below the native title bar and toolbar. SwiftUI's
/// full-size content mode otherwise places both split columns under the chrome.
struct WindowContentLayout: NSViewRepresentable {
    func makeNSView(context: Context) -> WindowLayoutAnchor { WindowLayoutAnchor() }
    func updateNSView(_ view: WindowLayoutAnchor, context: Context) { view.reserveWindowChrome() }
}

final class WindowLayoutAnchor: NSView {
    // This is a layout observer, not an interactive background or drag surface.
    override func hitTest(_ point: NSPoint) -> NSView? { nil }

    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        reserveWindowChrome()
        DispatchQueue.main.async { [weak self] in self?.reserveWindowChrome() }
    }
    override func layout() {
        super.layout()
        reserveWindowChrome()
    }
    func reserveWindowChrome() {
        guard let window else { return }
        if window.styleMask.contains(.fullSizeContentView) {
            window.styleMask.remove(.fullSizeContentView)
        }
        window.titlebarAppearsTransparent = false
        window.isMovable = true
    }
}
