import AppKit

@main struct WindowLayoutChecks {
    @MainActor static func main() {
        _ = NSApplication.shared
        NSApp.setActivationPolicy(.prohibited)
        for size in [NSSize(width:900,height:560),NSSize(width:1100,height:750)] {
            let window=NSWindow(contentRect:NSRect(origin:.zero,size:size),styleMask:[.titled,.resizable,.fullSizeContentView],backing:.buffered,defer:false)
            window.toolbar=NSToolbar(identifier:"layout-check")
            window.isMovable=false // Reproduce a hosting/presentation update disabling drag.
            let content=NSView(frame:NSRect(origin:.zero,size:size))
            let anchor=WindowLayoutAnchor(frame:.zero)
            content.addSubview(anchor)
            window.contentView=content
            RunLoop.main.run(until:Date().addingTimeInterval(0.1))
            precondition(!window.styleMask.contains(.fullSizeContentView))
            precondition(!window.titlebarAppearsTransparent)
            precondition(window.isMovable,"The native title bar must remain draggable")
            precondition(!window.isMovableByWindowBackground,"Transcript selection must not drag the window")
            precondition(anchor.hitTest(.zero)==nil,"The layout anchor must not intercept mouse events")
            precondition(content.frame.height<=window.contentLayoutRect.height+1,"Content must be below the toolbar")
            window.setContentSize(NSSize(width:size.width,height:size.height-100))
            window.isMovable=false
            anchor.reserveWindowChrome()
            precondition(window.isMovable,"Layout updates must restore title-bar dragging")
            precondition(content.frame.height<=window.contentLayoutRect.height+1,"Resizing must preserve the toolbar inset")
        }
        print("Window layout checks passed: title-bar dragging, mouse passthrough, native toolbar exclusion, and resizing.")
    }
}
