import SwiftUI
@main
struct AlephNotesApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @StateObject private var model = MeetingViewModel()
    var body: some Scene {
        Window("Aleph Notes", id: "transcripts") {
            TranscriptView().environmentObject(model)
                .frame(minWidth: 850, minHeight: 560)
                .task { while !Task.isCancelled { await model.refresh(); try? await Task.sleep(for: .seconds(2)) } }
        }
        MenuBarExtra("Aleph Notes", systemImage: model.active == nil ? "waveform" : "record.circle.fill") {
            MenuBarView().environmentObject(model)
        }

    }
}
