import SwiftUI

@MainActor
final class DebugConsoleModel: ObservableObject {
    @Published var snapshot = DebugSnapshot()
    @Published var live = true
    @Published var filter = ""
    @Published var problemsOnly = false
}

struct DebugConsoleView: View {
    @EnvironmentObject var model: MeetingViewModel
    @StateObject private var console = DebugConsoleModel()
    private var visible: [DebugEvent] {
        console.snapshot.events.filter { row in
            (!console.problemsOnly || ["WARNING", "ERROR", "CRITICAL"].contains(row.level)) && (console.filter.isEmpty || row.text.localizedCaseInsensitiveContains(console.filter))
        }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                DialogCloseButton().frame(width: 16, height: 16)
                Label("Debug Console · \(BuildInfo.label)", systemImage: "terminal").font(.title2.bold())
                Spacer()
                Toggle("Live", isOn: $console.live).toggleStyle(.switch).controlSize(.small)
            }
            Text(console.snapshot.estimate.stage ?? (model.processing?.stage == "idle" ? "Idle / waiting for saved audio" : "Waiting for processing telemetry"))
                .font(.headline)
            if let id = console.snapshot.meetingID {
                Text("Session: " + (model.meetings.first(where: { $0.id == id })?.title ?? id)).font(.caption).textSelection(.enabled)
            }
            if let sleep = model.sleepPrevention, sleep.supported {
                Label(sleep.error ?? (sleep.active ? "Preventing system sleep while processing on external power. The display may sleep." : sleep.processing && !sleep.on_ac ? "Processing on battery: normal sleep settings apply." : "Sleep prevention is inactive."),
                      systemImage: sleep.active ? "cup.and.saucer.fill" : "moon.zzz")
                    .font(.caption).foregroundStyle(AlephTheme.secondary)
            }
            if let queue = console.snapshot.queue { Text(queue).font(.caption.monospaced()).foregroundStyle(AlephTheme.secondary) }
            if let progress = console.snapshot.progress { Text(progress).font(.callout.monospacedDigit()) }
            HStack(spacing: 20) {
                metric("Backend CPU", console.snapshot.backendCPU.map { String(format: "%.0f%%", $0) } ?? "—")
                metric("System CPU", console.snapshot.systemCPU.map { String(format: "%.0f%%", $0) } ?? "—")
                metric("Backend memory", console.snapshot.rss.map { ByteCountFormatter.string(fromByteCount: $0, countStyle: .memory) } ?? "—")
                metric("Recent errors", String(console.snapshot.errors))
            }
            if let updated = console.snapshot.updated {
                Text("Sample: \(updated.formatted(date: .omitted, time: .standard)) · backend CPU: 100% = one CPU core. Ollama runs separately; GPU usage is not measured.")
                    .font(.caption).foregroundStyle(AlephTheme.secondary)
                if Date().timeIntervalSince(updated) > 35 { Text("Resource sample is stale; it does not show current CPU usage.").font(.caption).foregroundStyle(AlephTheme.warning) }
            }
            HStack {
                if model.processingControl?.can_pause == true {
                    Button("Pause previous processing") { Task { await model.setProcessingPaused(true) } }.disabled(model.processingControlBusy || model.backendStarting)
                }
                if model.processingControl?.hasPausedWork == true {
                    Button("Resume processing") { Task { await model.setProcessingPaused(false) } }.disabled(model.processingControlBusy || model.backendStarting)
                }
                Spacer()
                RestartBackendButton()
                Button("Copy diagnostics") {
                    Diagnostics.action("copy_diagnostics")
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString("Aleph Notes \(BuildInfo.label)\nStage: \(console.snapshot.estimate.stage ?? "unknown")\nBackend CPU: \(console.snapshot.backendCPU.map { String(format: "%.0f%%", $0) } ?? "unknown")\n" + visible.map(\.text).joined(separator: "\n"), forType: .string)
                }
                Button("Open logs folder") { Diagnostics.action("open_logs"); NSWorkspace.shared.open(Diagnostics.folder) }
            }
            if let error = model.error { Text(error).font(.caption).foregroundStyle(AlephTheme.warning) }
            if let warning = model.warning { Text(warning).font(.caption).foregroundStyle(AlephTheme.warning) }
            HStack {
                TextField("Filter events…", text: $console.filter).textFieldStyle(.roundedBorder)
                Toggle("Warnings / errors only", isOn: $console.problemsOnly)
            }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 6) {
                    if visible.isEmpty { Text("No matching events yet.").foregroundStyle(AlephTheme.secondary) }
                    ForEach(visible.reversed()) { row in
                        Text("\(row.time?.formatted(date: .omitted, time: .standard) ?? "—")  \(row.text)")
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(["WARNING", "ERROR", "CRITICAL"].contains(row.level) ? AlephTheme.warning : AlephTheme.text)
                            .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            }.padding(10).background(AlephTheme.surface).clipShape(RoundedRectangle(cornerRadius: 8))
            Text("Newest events first · refreshes every 2 seconds while open · metadata only; transcript and prompt text are excluded. Stack locations and error types are available in app.log.")
                .font(.caption).foregroundStyle(AlephTheme.secondary)
        }.padding(20).frame(width: 880, height: 660)
            .onChange(of: console.live) { _, value in Diagnostics.action("console_live", fields: ["enabled": value]) }
            .onChange(of: console.problemsOnly) { _, value in Diagnostics.action("console_warning_filter", fields: ["enabled": value]) }
            .onChange(of: console.filter) { _, value in Diagnostics.action("console_text_filter", fields: ["count": value.count]) }
            .task {
                while !Task.isCancelled {
                    if console.live {
                        let folder = Diagnostics.folder
                        console.snapshot = await Task.detached(priority: .utility) { DebugSnapshot.load(folder: folder) }.value
                    }
                    try? await Task.sleep(for: .seconds(2))
                }
            }
    }
    private func metric(_ title: String, _ value: String) -> some View {
        VStack(alignment: .leading) { Text(title).font(.caption).foregroundStyle(AlephTheme.secondary); Text(value).font(.headline.monospacedDigit()) }
    }
}

struct RestartBackendButton: View {
    @EnvironmentObject var model: MeetingViewModel
    var body: some View {
        Button(model.backendRestarting ? (model.backendStarting ? "Reconnecting…" : "Restarting…") : model.backendStarting ? "Reconnect backend" : "Restart backend", systemImage:"arrow.clockwise") { model.restartBackend?() }
            .disabled(!BackendStartupDecision.recoveryEnabled(connecting:model.backendStarting,recordingActive:model.active != nil,recordingBusy:model.recordingBusy,recovering:model.backendRestarting) || model.restartBackend == nil)
            .help(model.backendStarting ? "Retry the connection. If previous work is saving, reconnect after its saved boundary." : model.active != nil ? "Stop recording before restarting the backend." : "Finish the current processing operation, then restart and reconnect. Saved work is preserved.")
    }
}
