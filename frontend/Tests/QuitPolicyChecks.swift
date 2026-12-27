import Foundation

@main struct QuitPolicyChecks {
    static func main() {
        precondition(QuitPolicy.next(ownedBackendRunning:true,recordingActive:true) == .stopOwnedBackend)
        precondition(QuitPolicy.next(ownedBackendRunning:true,recordingActive:false) == .stopOwnedBackend)
        precondition(QuitPolicy.next(ownedBackendRunning:false,recordingActive:true) == .stopExternalRecording)
        precondition(QuitPolicy.next(ownedBackendRunning:false,recordingActive:false) == .exitFrontend)
        print("Quit policy checks passed: owned service shutdown, external capture safety, and immediate frontend exit.")
    }
}
