import Foundation
struct Meeting: Codable, Identifiable, Hashable {
    let id: String
    let title: String
    var notes: String? = nil
    let start_time: String
    let end_time: String?
    let diarization_status: String?
    var manual_processing: Int? = nil
    var processing_requested: Int? = nil
    var ingestion_cleanup: Int? = nil
    var only_speaker: String? = nil
    var live_speakers: Int? = nil
    var transcription_model: String? = nil
    var accurate_status: String? = nil
    var accurate_error: String? = nil
    var processing: SessionProcessing? = nil
    let diarization_error: String?
}
struct Segment: Codable, Identifiable, Hashable {
    let id: Int
    let meeting_id: String
    let start_sec: Double
    let end_sec: Double
    let transcript: String
    let speaker: String?
    var suppressed_fragment: Int? = nil
    var speaker_uncertain: Int? = nil
    var recognition_uncertain: Int? = nil
    var speaker_name: String? = nil
    func isVisible(for only: String?, includeFragments: Bool = false) -> Bool { (includeFragments || suppressed_fragment != 1) && (only == nil || speaker == nil || speaker == only || speaker_uncertain == 1) }
    var displaySpeaker: String? { speaker_name ?? speaker }
    var original_transcript: String? = nil
    var isEdited: Bool { original_transcript.map { $0 != transcript } ?? false }
    var timestamp: String { String(format: "%02d:%02d", Int(start_sec)/60, Int(start_sec)%60) }
}
struct Chunk: Codable { var live_speaker_status: String? = nil; var live_speaker_error: String? = nil; let chunk_number: Int; let status: String; let error: String? }
struct Transcript: Codable { var excluded_segments: Int? = nil; let segments: [Segment]; let chunks: [Chunk]; let diarization_status: String?; let diarization_error: String? }
struct SleepPrevention: Codable { let supported: Bool; let processing: Bool; let on_ac: Bool; let active: Bool; let error: String? }
struct ProcessingQueueItem: Codable, Identifiable {
    let id: String
    let meeting_id: String
    let title: String
    var notes: String? = nil
    let stage: String
    let state: String
    let error: String?
    var engine: String? = nil
    var created_at: String? = nil
    var position: Int? = nil
    var is_paused: Bool? = nil
    var prerequisite_stage: String? = nil
}

struct Health: Codable {
    var processing_queue_supported: Bool? = nil
    var restart_supported: Bool? = nil
    var frontend_disconnect_supported: Bool? = nil
    var app_managed: Bool? = nil
    var app_shutdown_supported: Bool? = nil
    let sleep_prevention: SleepPrevention?
    let backend_build: Int?
    let logging_error: String?
    let active_meeting_id: String?
    let recording_error: String?
    let transcription_worker_alive: Bool?
    let transcription_error: String?
    let storage: StorageInfo?
    let processing: ProcessingState?
    let processing_control: ProcessingControl?
    let resources: Resources
}
struct StorageInfo: Codable { let free_bytes: Int64; let reserve_bytes: Int64 }
struct ProcessingControl: Codable {
    let paused_batches: Int?
    var hasPausedWork: Bool { paused_meetings > 0 || (paused_batches ?? 0) > 0 }
    let paused_meetings: Int
    let pausing: Bool
    let can_pause: Bool
    let current_stage: String?
}
struct ProcessingState: Codable { let stage: String; let paused: Bool; let reason: String?; let mode: String? }
struct Resources: Codable { let memory_percent: Double; let battery_warning: Bool }
struct AudioDevice: Codable, Identifiable { let id: Int; let name: String }
struct AudioFilterSettings: Codable {
    var rumble = false
    var hum_hz = 0
    var denoise = false
    var normalize = false
}
struct AppSettings: Codable {
    var audio_filters: AudioFilterSettings?
    var transcription_engine: String? = "cpu"
    var transcription_model: String? = "hebrew_large"
    var accurate_transcription: Bool? = true
    var clean_fragments: Bool? = true
    var transcription_topic: String? = ""
    var transcription_vocabulary: String? = ""
    var language = "he"
    var input_device: Int?
    var chunk_seconds: Int = 120
    var database_location: String?
    var speaker_labels: Bool = true
    var live_speakers: Bool? = true
    var speaker_model_available: Bool?
    var retain_audio_for_debug: Bool = false
    var review_provider: String?
    var review_model: String?
    var openai_model: String?
    var deepseek_model: String?
    var openai_api_key: String?
    var deepseek_api_key: String?
    var openai_key_saved: Bool?
    var deepseek_key_saved: Bool?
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
    var audio_unresolved: Int? = nil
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
    var acceptAllCount: Int { proposals.filter { $0.decision == "pending" && ($0.audio_unresolved ?? 0) == 0 && $0.blocked == 0 && $0.original != $0.proposed }.count }
    var running: Bool { state == "queued" || state == "running" }
    var phaseIndex: Int { ["context", "correction", "audio", "validation"].firstIndex(of: phase) ?? 0 }
}
struct AudioMeeting: Codable, Identifiable {
    let meeting_id: String
    let title: String
    var notes: String? = nil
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


struct BatchReviewRun: Codable, Identifiable {
    let id: String
    let state: String
    let message: String
    let total: Int
    let completed: Int
    let succeeded: Int
    let failed: Int
    let skipped: Int
    let items: [BatchReviewItem]
}
struct BatchReviewItem: Codable, Identifiable {
    let id: Int
    let meeting_id: String
    let title: String
    var notes: String? = nil
    let state: String
    let message: String?
    let phase: String?
    let completed: Int?
    let total: Int?
    let review_message: String?
}

struct SessionProcessing: Codable, Hashable {
    var is_active: Bool? = nil
    var activity_label: String? = nil
    var completed: Int? = nil
    var total: Int? = nil
    var progress_text: String? = nil
    var phase_text: String? = nil
    var step_text: String? = nil
    var progress_pending: String? = nil
    let state: String
    let label: String
    let detail: String
    let progress: Double?
    let shows_progress: Bool
}

struct LectureMaterial: Codable, Identifiable {
    let id: String
    let filename: String
    let state: String
    let completed: Int
    let total: Int
    let error: String?
    let warning: String?
    var progressLabel: String {
        if state == "ready" { return "Ready · \(completed) pages" }
        if state == "extracting" { return total > 0 ? "Extracting \(completed) out of \(total) pages" : "Reading document…" }
        return state == "failed" ? "Extraction failed" : "Queued for extraction"
    }
}
struct LectureContext: Codable {
    let documents: [LectureMaterial]
    let terms: [String]
    let fingerprint: String
}
