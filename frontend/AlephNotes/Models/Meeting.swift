import Foundation
struct Meeting: Codable, Identifiable, Hashable {
    let id: String
    let title: String
    let start_time: String
    let end_time: String?
    let diarization_status: String?
    let diarization_error: String?
}
struct Segment: Codable, Identifiable, Hashable {
    let id: Int
    let meeting_id: String
    let start_sec: Double
    let end_sec: Double
    let transcript: String
    let speaker: String?
    var speaker_name: String? = nil
    var displaySpeaker: String? { speaker_name ?? speaker }
    var original_transcript: String? = nil
    var isEdited: Bool { original_transcript.map { $0 != transcript } ?? false }
    var timestamp: String { String(format: "%02d:%02d", Int(start_sec)/60, Int(start_sec)%60) }
}
struct Chunk: Codable { let chunk_number: Int; let status: String; let error: String? }
struct Transcript: Codable { let segments: [Segment]; let chunks: [Chunk]; let diarization_status: String?; let diarization_error: String? }
struct Health: Codable {
    let active_meeting_id: String?
    let recording_error: String?
    let transcription_worker_alive: Bool?
    let transcription_error: String?
    let storage: StorageInfo?
    let processing: ProcessingState?
    let resources: Resources
}
struct StorageInfo: Codable { let free_bytes: Int64; let reserve_bytes: Int64 }
struct ProcessingState: Codable { let stage: String; let paused: Bool; let reason: String? }
struct Resources: Codable { let memory_percent: Double; let battery_warning: Bool }
struct AudioDevice: Codable, Identifiable { let id: Int; let name: String }
struct AppSettings: Codable {
    var input_device: Int?
    var chunk_seconds: Int = 30
    var database_location: String?
    var speaker_labels: Bool = true
    var speaker_model_available: Bool?
    var retain_audio_for_debug: Bool = false
    var review_model: String?
}

struct ReviewEntity: Codable, Identifiable {
    let value: String
    let kind: String
    let evidence_ids: [Int]
    var id: String { kind + ":" + value }
}
struct ReviewAnalysis: Codable {
    var domains: [String]?
    var languages: [String]?
    var entities: [ReviewEntity]?
    var vocabulary: [String]?
}
struct ReviewProposal: Codable, Identifiable {
    let id: Int
    let segment_id: Int
    let original: String
    let proposed: String
    let reason: String
    let uncertain: Int
    let blocked: Int
    let start_sec: Double
    let audio_evidence: String?
    let decision: String
}
struct ReviewJob: Codable, Identifiable {
    let id: String
    let meeting_id: String
    let state: String
    let phase: String
    let completed: Int
    let total: Int
    let message: String
    let error: String?
    let audio_available: Int
    let cancel_requested: Int
    let analysis: ReviewAnalysis
    let proposals: [ReviewProposal]
    var acceptAllCount: Int { proposals.filter { $0.decision == "pending" && $0.blocked == 0 && $0.original != $0.proposed }.count }
    var running: Bool { state == "queued" || state == "running" }
    var phaseIndex: Int { ["context", "correction", "audio", "validation"].firstIndex(of: phase) ?? 0 }
}
struct AudioMeeting: Codable, Identifiable {
    let meeting_id: String
    let title: String
    let bytes: Int64
    let can_clean: Bool
    var id: String { meeting_id }
}
struct AudioLibrary: Codable {
    let total_bytes: Int64
    let reclaimable_bytes: Int64
    let meetings: [AudioMeeting]
}

struct SpeakerRenameTarget: Identifiable {
    let meetingID: String
    let speaker: String
    let displayName: String
    var id: String { meetingID + ":" + speaker }
}
