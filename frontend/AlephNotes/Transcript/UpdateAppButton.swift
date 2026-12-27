import SwiftUI

struct UpdateAppButton: View {
    @EnvironmentObject private var model: MeetingViewModel
    var body: some View {
        if model.updateAvailable || model.updatingApp {
            Button(model.updatingApp ? model.updateStatus : "Update Available", systemImage: "arrow.down.circle") {
                model.updateApp?()
            }
            .disabled(model.updateApp == nil || model.updatingApp || model.backendRestarting || model.recordingBusy)
            .help("Update the app and backend. Work is saved and the app restarts automatically.")
        }
    }
}

struct UpdateProgressView: View {
    @EnvironmentObject private var model: MeetingViewModel
    var body: some View {
        if model.updatingApp {
            VStack(alignment: .leading, spacing: 8) {
                Label(model.updateStatus, systemImage: "arrow.down.circle")
                    .font(.callout.weight(.medium))
                ProgressView(value: model.updateProgress, total: 1)
                    .progressViewStyle(.linear)
                    .accessibilityLabel("Update progress")
                    .accessibilityValue(model.updateStatus)
                if let started = model.updateStartedAt {
                    TimelineView(.periodic(from: started, by: 1)) { context in
                        Text(model.updateProgress >= 0.9
                             ? "Saving work and restarting automatically…"
                             : AppUpdater.elapsedText(startedAt: started, lastOutputAt: model.updateLastOutputAt, now: context.date))
                            .font(.caption).foregroundStyle(AlephTheme.secondary)
                    }
                }
                Button("View update log") { NSWorkspace.shared.open(Diagnostics.folder.appendingPathComponent("update.log")) }
                    .buttonStyle(.link).help("Open the live build output")
                Text("Your work will be saved. The app will restart automatically when ready.")
                    .font(.caption).foregroundStyle(AlephTheme.secondary)
            }.padding(14).frame(maxWidth: .infinity, alignment: .leading)
                .background(Color.accentColor.opacity(0.08), in: RoundedRectangle(cornerRadius: 12))
        }
    }
}
