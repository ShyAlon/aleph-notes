import Foundation
import Darwin

@main
struct BackendConnectionChecks {
    static func main() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let path = folder.appendingPathComponent("backend.lock").path
        let freeInitially = try BackendLock.isHeld(at: path)
        precondition(!freeInitially)
        FileManager.default.createFile(atPath: path, contents: nil)
        let fd = Darwin.open(path, O_RDWR)
        precondition(fd >= 0)
        defer { Darwin.close(fd) }
        precondition(flock(fd, LOCK_EX | LOCK_NB) == 0)
        let held = try BackendLock.isHeld(at: path)
        precondition(held)
        flock(fd, LOCK_UN)
        let freeAfter = try BackendLock.isHeld(at: path)
        precondition(!freeAfter)
        let incomplete = Data("HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{".utf8)
        let length = try SocketClient.responseLength(incomplete)!
        precondition(incomplete.count < length)
        var complete = incomplete; complete.append(Data("}".utf8))
        precondition(complete.count == length)
        let emptyLength = try SocketClient.responseLength(Data("HTTP/1.1 204 OK\r\ncontent-length: 0\r\n\r\n".utf8))
        precondition(emptyLength != nil)
        do {
            _ = try SocketClient.responseLength(Data("HTTP/1.1 200 OK\r\nContent-Length: 9223372036854775807\r\n\r\n".utf8))
            fatalError("Oversized lengths must be rejected")
        } catch {}
        precondition(BackendStartupDecision.next(lockHeld: true, ownedProcessRunning: nil, launchedThisAttempt: false) == .waitForOwner)
        precondition(BackendStartupDecision.next(lockHeld: false, ownedProcessRunning: nil, launchedThisAttempt: false) == .launch)
        precondition(BackendStartupDecision.next(lockHeld: false, ownedProcessRunning: false, launchedThisAttempt: false) == .launch)
        precondition(BackendStartupDecision.next(lockHeld: false, ownedProcessRunning: false, launchedThisAttempt: true) == .failedLaunch)
        precondition(BackendStartupDecision.next(lockHeld: false, ownedProcessRunning: true, launchedThisAttempt: true) == .waitForStartup)
        precondition(BackendStartupDecision.recoveryEnabled(connecting:true,recordingActive:false,recordingBusy:false,recovering:false))
        precondition(BackendStartupDecision.recoveryEnabled(connecting:true,recordingActive:true,recordingBusy:false,recovering:false)) // stale capture state must not prevent a safe reconnect
        precondition(!BackendStartupDecision.recoveryEnabled(connecting:false,recordingActive:true,recordingBusy:false,recovering:false))
        precondition(!BackendStartupDecision.recoveryEnabled(connecting:true,recordingActive:false,recordingBusy:true,recovering:false))
        precondition(!BackendStartupDecision.recoveryEnabled(connecting:true,recordingActive:false,recordingBusy:false,recovering:true))
        precondition(Failure.connection("offline").localizedDescription == "offline")
        print("Backend connection checks passed: lock ownership and bounded HTTP response framing.")
    }
}
