enum SettingsTab: String, CaseIterable, Identifiable {
    case recording = "Recording", transcription = "Transcription", speakers = "Speakers", review = "Review", storage = "Storage", diagnostics = "Diagnostics"
    var id: String { rawValue }
    var icon: String {
        switch self {
        case .recording: return "mic"
        case .transcription: return "waveform"
        case .speakers: return "person.2"
        case .review: return "sparkles"
        case .storage: return "externaldrive"
        case .diagnostics: return "stethoscope"
        }
    }
}

