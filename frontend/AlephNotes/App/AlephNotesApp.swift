import SwiftUI
@main
struct AlephNotesApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @StateObject private var model = MeetingViewModel()
    @StateObject private var pomodoro = PomodoroModel()
    var body: some Scene {
        Window("Aleph Notes", id: "transcripts") {
            TranscriptView().environmentObject(model).environmentObject(pomodoro)
                .navigationTitle(pomodoro.windowTitle)
                .onChange(of: model.active) { old, new in
                    if let new, new != old { pomodoro.recordingStarted() }
                }
                .background(AppLifecycleBridge(delegate: appDelegate).environmentObject(model).environmentObject(pomodoro))
                .frame(minWidth: 850, minHeight: 560)
                .task { while !Task.isCancelled { await model.refresh(); await appDelegate.checkForUpdates(); try? await Task.sleep(for: .seconds(2)) } }
        }
        .commands {
            CommandGroup(after: .appInfo) { UpdateAppButton().environmentObject(model) }
        }
        MenuBarExtra {
            MenuBarView().environmentObject(model)
        } label: {
            HStack(spacing: 4) {
                Image(systemName: model.active == nil ? "waveform" : "record.circle.fill")
                if pomodoro.clock.isRunning {
                    Text(pomodoro.timeLabel).monospacedDigit()
                }
            }
            .help(pomodoro.clock.isRunning
                  ? "Aleph Notes · \(pomodoro.clock.phase.rawValue) · \(pomodoro.timeLabel) remaining"
                  : "Aleph Notes")
            .accessibilityLabel(pomodoro.clock.isRunning
                                ? "Aleph Notes, \(pomodoro.clock.phase.rawValue) timer, \(pomodoro.timeLabel) remaining"
                                : "Aleph Notes")
        }

    }
}
