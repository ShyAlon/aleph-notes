import SwiftUI

struct PomodoroToolbar: View {
    @EnvironmentObject var timer: PomodoroModel
    var body: some View {
        Button { timer.showingControls.toggle() } label: {
            Label("\(timer.clock.phase.rawValue) \(timer.timeLabel)", systemImage: timer.focusError != nil ? "exclamationmark.triangle" : (timer.clock.isRunning ? "timer" : "timer.circle"))
                .monospacedDigit()
        }
        .help(timer.focusError ?? "Pomodoro timer — start, pause, reset, and change settings")
        .popover(isPresented: $timer.showingControls) {
            VStack(alignment: .leading, spacing: 14) {
                Text("Pomodoro").font(.headline)
                HStack {
                    Text(timer.clock.phase.rawValue).foregroundStyle(AlephTheme.secondary)
                    Spacer()
                    Text(timer.timeLabel).font(.system(size: 32, weight: .medium, design: .rounded)).monospacedDigit()
                }
                HStack {
                    Button(timer.clock.isRunning ? "Pause" : "Start") {
                        if timer.clock.isRunning { timer.pause() } else { timer.start() }
                    }.buttonStyle(.borderedProminent)
                    Button("Reset") { timer.reset() }
                }
                Stepper("Focus: \(timer.focusMinutes) minutes", value: $timer.focusMinutes, in: 1...180)
                Stepper("Break: \(timer.restMinutes) minutes", value: $timer.restMinutes, in: 1...60)
                Text("Duration changes apply to the next phase. Focus and breaks repeat until paused or reset.")
                    .font(.caption).foregroundStyle(AlephTheme.secondary)
                Toggle("Start with each recording", isOn: $timer.autoStart)
                Divider()
                Text("When a session ends").font(.subheadline.bold())
                Toggle("In-app banner", isOn: $timer.banner)
                Toggle("Play a sound", isOn: $timer.sound)
                Toggle("Spoken announcement", isOn: $timer.speech)
                Toggle("Bounce Dock icon", isOn: $timer.dock)
                Divider()
                Toggle("Work Focus during focus sessions", isOn: $timer.workFocus)
                Text("In Shortcuts, create “Aleph Work Focus On” with Set Focus → Work → On until turned off, and “Aleph Work Focus Off” with Set Focus → Work → Off. Work Focus turns off during breaks, when paused, or on reset.")
                    .font(.caption).foregroundStyle(AlephTheme.secondary).textSelection(.enabled)
                Button("Open Shortcuts") { NSWorkspace.shared.open(URL(fileURLWithPath: "/System/Applications/Shortcuts.app")) }
                if let error = timer.focusError {
                    Text(error).font(.caption).foregroundStyle(AlephTheme.warning)
                    Button("Retry Work Focus") { timer.retryFocus() }
                }
            }.padding(20).frame(width: 360).alephAppearance()
        }
        .onChange(of: timer.focusMinutes) { _, _ in timer.durationsChanged() }
        .onChange(of: timer.restMinutes) { _, _ in timer.durationsChanged() }
    }
}

struct PomodoroBanner: View {
    @EnvironmentObject var timer: PomodoroModel
    var body: some View {
        if let message = timer.message {
            HStack {
                Label(message, systemImage: "timer")
                Spacer()
                Button { timer.message = nil } label: { Image(systemName: "xmark") }
                    .buttonStyle(.plain).help("Dismiss timer notification")
            }.padding(12).background(AlephTheme.surface, in: RoundedRectangle(cornerRadius: 10))
                .padding(.horizontal).padding(.top, 8)
        }
    }
}
