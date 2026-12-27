import Foundation

@main struct PomodoroChecks {
    static func main() {
        let now = Date(timeIntervalSince1970: 1000)
        var clock = PomodoroClock()
        precondition(clock.remaining == 1500 && !clock.isRunning)
        clock.start(at: now)
        precondition(clock.tick(at: now.addingTimeInterval(60), focus: 25, rest: 5) == nil)
        precondition(clock.remaining == 1440)
        clock.pause(at: now.addingTimeInterval(90))
        precondition(clock.remaining == 1410 && !clock.isRunning)
        precondition(clock.tick(at: now.addingTimeInterval(9000), focus: 25, rest: 5) == nil)
        clock.start(at: now)
        precondition(clock.tick(at: now.addingTimeInterval(1410), focus: 30, rest: 7) == .focus)
        precondition(clock.phase == .rest && clock.remaining == 420 && clock.isRunning)
        precondition(clock.tick(at: now.addingTimeInterval(1830), focus: 30, rest: 7) == .rest)
        precondition(clock.phase == .focus && clock.remaining == 1800)
        precondition(clock.tick(at: now.addingTimeInterval(20000), focus: 30, rest: 7) == .focus)
        precondition(clock.remaining == 420)
        precondition(clock.tick(at: now.addingTimeInterval(20000), focus: 30, rest: 7) == nil)
        clock.reset(minutes: 15)
        precondition(clock.phase == .focus && clock.remaining == 900 && !clock.isRunning)
        print("Pomodoro checks passed: defaults, pause/resume, custom cycles, sleep recovery, and reset.")
    }
}
