import Foundation

enum BackendStartupDecision: Equatable {
    case waitForOwner, waitForStartup, launch, failedLaunch
    static func recoveryEnabled(connecting: Bool, recordingActive: Bool, recordingBusy: Bool, recovering: Bool) -> Bool {
        !recovering && !recordingBusy && (connecting || !recordingActive)
    }
    static func next(lockHeld: Bool, ownedProcessRunning: Bool?, launchedThisAttempt: Bool) -> Self {
        if lockHeld { return .waitForOwner }
        if ownedProcessRunning == true { return .waitForStartup }
        if launchedThisAttempt { return .failedLaunch }
        return .launch
    }
}
