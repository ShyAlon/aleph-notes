// Standalone UI fixture: exercises real input/focus without accessing meetings.
import SwiftUI
@MainActor final class TitleFixture: ObservableObject {
    @Published var draft = "Original title"
    @Published var saved = "Original title"
    @Published var editing = false
    @Published var refreshes = 0
}
@main struct TitleEditorUITestApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @StateObject private var fixture = TitleFixture()
    var body: some Scene {
        Window("Title editor verification", id: "title-check") {
            VStack(alignment: .leading, spacing: 12) {
                Text("Title editor verification").font(.headline)
                if fixture.editing {
                    TitleTextField(text: $fixture.draft, enabled: true,
                        onCommit: { fixture.saved = fixture.draft; fixture.editing = false },
                        onCancel: { fixture.editing = false }).frame(height: 42)
                } else {
                    Button("Edit title") { fixture.draft = fixture.saved; fixture.editing = true }
                }
                Text("Draft: " + fixture.draft)
                Text("Saved: " + fixture.saved)
                Text("Refreshes: \(fixture.refreshes)")
                Button("Quit test") { NSApp.terminate(nil) }
            }.padding(24).frame(width: 500)
                .task {
                    while !Task.isCancelled {
                        try? await Task.sleep(for: .milliseconds(250))
                        fixture.refreshes += 1
                    }
                }
        }
    }
}
