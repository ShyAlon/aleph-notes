import Foundation

struct PomodoroClock {
    enum Phase: String { case focus = "Focus", rest = "Break" }
    private(set) var phase: Phase = .focus
    private(set) var remaining: TimeInterval = 25 * 60
    private(set) var deadline: Date?
    var isRunning: Bool { deadline != nil }

    mutating func start(at now: Date = Date()) { deadline = now.addingTimeInterval(remaining) }
    mutating func pause(at now: Date = Date()) {
        if let deadline { remaining = max(0, deadline.timeIntervalSince(now)) }
        deadline = nil
    }
    mutating func reset(minutes: Int) {
        phase = .focus
        remaining = TimeInterval(minutes * 60)
        deadline = nil
    }
    // Advance once after sleep rather than emitting a backlog of missed alerts.
    mutating func tick(at now: Date = Date(), focus: Int, rest: Int) -> Phase? {
        guard let deadline else { return nil }
        remaining = max(0, deadline.timeIntervalSince(now))
        guard remaining <= 0 else { return nil }
        let completed = phase
        phase = phase == .focus ? .rest : .focus
        remaining = TimeInterval((phase == .focus ? focus : rest) * 60)
        self.deadline = now.addingTimeInterval(remaining)
        return completed
    }
}
