import SwiftUI
struct MenuBarView: View {
    @EnvironmentObject var model: MeetingViewModel
    @Environment(\.openWindow) var openWindow
    var body: some View {
        Text(model.active == nil ? "Ready to record" : "Recording…").task { await model.refresh() }
        Button(model.active == nil ? "Start Recording" : "Stop Recording") { Task { await model.toggleRecording() } }.disabled(model.busy)
        Button("Open Window") { openWindow(id: "transcripts"); NSApp.activate(ignoringOtherApps: true) }
        Button("Settings…") {
            model.renamingMeeting = nil
            model.showSettings = true
            openWindow(id: "transcripts")
            NSApp.activate(ignoringOtherApps: true)
        }
        Button("Clean up retained audio…") {
            model.requestAudioCleanup()
            openWindow(id: "transcripts")
            NSApp.activate(ignoringOtherApps: true)
        }
        Divider()
        Button("Quit") {
            Task {
                if model.active != nil { await model.toggleRecording() }
                if model.active == nil { NSApp.terminate(nil) }
            }
        }
    }
}
