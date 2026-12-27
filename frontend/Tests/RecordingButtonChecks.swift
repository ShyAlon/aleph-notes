import AppKit

@main struct RecordingButtonChecks {
    @MainActor static func main() {
        var clicks = 0
        let coordinator = RecordingButton.Coordinator { clicks += 1 }
        let button = RecordingControl(title: "Start recording", target: coordinator, action: #selector(RecordingButton.Coordinator.clicked))
        button.isEnabled = true
        button.performClick(nil)
        precondition(clicks == 1, "Native control must deliver its action")
        button.isEnabled = false
        button.performClick(nil)
        precondition(clicks == 1, "Disabled requests must not fire")
        button.isEnabled = true
        coordinator.action = { clicks += 10 }
        button.performClick(nil)
        precondition(clicks == 11, "Control must use the refreshed action")
        print("Recording control checks passed: native hit action, disabled state, and refreshed callbacks.")
    }
}
