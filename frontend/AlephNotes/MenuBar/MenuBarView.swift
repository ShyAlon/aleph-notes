import SwiftUI
struct MenuBarView: View {
    @EnvironmentObject var model: MeetingViewModel
    @Environment(\.openWindow) var openWindow
    var body: some View {
        Text(model.active == nil ? "Ready to record" : "Recording…").task { await model.refresh() }
        Button(model.active == nil ? "Start Recording" : "Stop Recording") { model.recordingButtonPressed() }.disabled(model.recordingBusy).help(model.recordingButtonHelp)
        if let running = model.processingQueue.first(where: { $0.state == "running" }) {
            Button("Stop Processing") { Task { await model.stopRunningProcessing(running) } }
                .disabled(model.processingStopBusy || model.backendStarting)
        }
        if model.processingControl?.can_pause == true {
            Button("Pause previous processing") { Task { await model.setProcessingPaused(true) } }.disabled(model.processingControlBusy)
        }
        if model.processingControl?.hasPausedWork == true {
            Button("Resume previous processing") { Task { await model.setProcessingPaused(false) } }.disabled(model.processingControlBusy)
        }
        Button("Open Window") { Diagnostics.action("open_window"); openWindow(id: "transcripts"); NSApp.activate(ignoringOtherApps: true) }
        Button("Review All…") {
            openWindow(id: "transcripts")
            NSApp.activate(ignoringOtherApps: true)
            Task { await model.openBatchReview() }
        }.disabled(model.backendStarting || model.batchReviewBusy || model.showDebugConsole)
        Button("Debug Console…") {
            openWindow(id: "transcripts")
            NSApp.activate(ignoringOtherApps: true)
            model.openDebugConsole()
        }
        Button("Settings…") {
            Diagnostics.action("open_settings")
            model.renamingMeeting = nil
            model.showSettings = true
            openWindow(id: "transcripts")
            NSApp.activate(ignoringOtherApps: true)
        }.disabled(model.showDebugConsole)
        Button("Clean up retained audio…") {
            model.requestAudioCleanup()
            openWindow(id: "transcripts")
            NSApp.activate(ignoringOtherApps: true)
        }
        Divider()
        UpdateAppButton()
        Text(BuildInfo.label).foregroundStyle(.secondary)
        Button("Quit") {
            Diagnostics.action("menu_quit")
            NSApp.terminate(nil)
        }
    }
}
