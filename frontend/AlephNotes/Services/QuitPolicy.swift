import Foundation

/// Quitting must not depend on a possibly stale UI/startup task.
enum QuitPolicy: Equatable {
    case stopOwnedBackend
    case stopExternalRecording
    case exitFrontend

    static func next(ownedBackendRunning: Bool, recordingActive: Bool) -> Self {
        if ownedBackendRunning { return .stopOwnedBackend }
        if recordingActive { return .stopExternalRecording }
        return .exitFrontend
    }
}
