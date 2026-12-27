import SwiftUI
import AppKit
import AVFoundation

@MainActor
final class PomodoroModel: ObservableObject {
    @Published private(set) var clock = PomodoroClock()
    @Published var showingControls = false
    @Published var message: String?
    @Published var focusError: String?
    @Published var focusMinutes: Int { didSet { save(focusMinutes, "focusMinutes") } }
    @Published var restMinutes: Int { didSet { save(restMinutes, "restMinutes") } }
    @Published var autoStart: Bool { didSet { save(autoStart, "autoStart") } }
    @Published var banner: Bool { didSet { save(banner, "banner") } }
    @Published var sound: Bool { didSet { save(sound, "sound") } }
    @Published var speech: Bool { didSet { save(speech, "speech") } }
    @Published var dock: Bool { didSet { save(dock, "dock") } }
    @Published var workFocus: Bool { didSet { save(workFocus, "workFocus"); syncFocus() } }
    private let defaults: UserDefaults
    private let speaker = AVSpeechSynthesizer()
    private var timer: Timer?
    private var desiredFocus = false
    private var appliedFocus = false
    private var focusTask: Task<Void, Never>?

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        func flag(_ key: String, _ fallback: Bool) -> Bool { defaults.object(forKey: "pomodoro.\(key)") as? Bool ?? fallback }
        focusMinutes = min(180, max(1, defaults.object(forKey: "pomodoro.focusMinutes") as? Int ?? 25))
        restMinutes = min(60, max(1, defaults.object(forKey: "pomodoro.restMinutes") as? Int ?? 5))
        autoStart = flag("autoStart", true)
        banner = flag("banner", true); sound = flag("sound", true)
        speech = flag("speech", false); dock = flag("dock", false)
        workFocus = flag("workFocus", true)
        clock.reset(minutes: focusMinutes)
        timer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
            Task { @MainActor [weak self] in self?.tick() }
        }
    }
    private func save(_ value: Any, _ key: String) { defaults.set(value, forKey: "pomodoro.\(key)") }
    var timeLabel: String {
        let seconds = Int(ceil(clock.remaining))
        return String(format: "%02d:%02d", seconds / 60, seconds % 60)
    }
    var windowTitle: String {
        clock.isRunning ? "\(timeLabel) · \(clock.phase.rawValue) — Aleph Notes" : "Aleph Notes"
    }
    func start() { message = nil; clock.start(); syncFocus() }
    func pause() { clock.pause(); syncFocus() }
    func reset() { clock.reset(minutes: focusMinutes); message = nil; syncFocus() }
    func recordingStarted() { if autoStart { reset(); start() } }
    func durationsChanged() { if !clock.isRunning { reset() } }
    private func tick() {
        guard let completed = clock.tick(focus: focusMinutes, rest: restMinutes) else { return }
        let text = completed == .focus ? "Focus complete. Time for a \(restMinutes)-minute break." : "Break complete. Time for a \(focusMinutes)-minute focus session."
        if banner { message = text }
        if sound { NSSound(named: "Glass")?.play() }
        if speech { speaker.speak(AVSpeechUtterance(string: text)) }
        if dock { NSApp.requestUserAttention(.informationalRequest) }
        syncFocus()
    }
    // Serialize shortcut calls so a quick pause/reset cannot leave Work Focus on.
    private func syncFocus() {
        desiredFocus = workFocus && clock.isRunning && clock.phase == .focus
        guard focusTask == nil else { return }
        focusTask = Task { [weak self] in
            guard let self else { return }
            while appliedFocus != desiredFocus {
                let target = desiredFocus
                let name = target ? "Aleph Work Focus On" : "Aleph Work Focus Off"
                let succeeded = await Self.runShortcut(name)
                if !succeeded {
                    focusError = "Work Focus could not be changed. Create the two shortcuts described below, then retry."
                    break
                }
                appliedFocus = target
                focusError = nil
            }
            focusTask = nil
        }
    }
    func shutdown() async {
        pause()
        await focusTask?.value
    }
    func retryFocus() { syncFocus() }
    private nonisolated static func runShortcut(_ name: String) async -> Bool {
        await withCheckedContinuation { continuation in
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/shortcuts")
            process.arguments = ["run", name]
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            process.terminationHandler = { continuation.resume(returning: $0.terminationStatus == 0) }
            do { try process.run() } catch { continuation.resume(returning: false) }
        }
    }
}
