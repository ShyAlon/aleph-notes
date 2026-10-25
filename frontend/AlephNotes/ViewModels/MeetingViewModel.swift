import Foundation
import AppKit
import UniformTypeIdentifiers
@MainActor
final class MeetingViewModel: ObservableObject {
    let api = ApiClient()
    @Published var renamingSpeaker: SpeakerRenameTarget?
    @Published var speakerName = ""
    @Published var speakerRenameBusy = false
    @Published var speakerRenameError: String?
    @Published var review: ReviewJob?
    @Published var showReview = false
    @Published var showOriginal = false
    @Published var audioLibrary: AudioLibrary?
    @Published var confirmingAudioCleanup = false
    private var pendingAudioCleanup = false
    @Published var cleanupMeetingID: String?
    @Published var reviewBusy = false
    @Published var editingTitle = false
    @Published var inlineTitle = ""
    @Published var feedback: String?
    @Published var exporting = false
    private var feedbackTask: Task<Void, Never>?
    @Published var renamingMeeting: Meeting?
    @Published var renameTitle = ""
    @Published var deletingMeeting: Meeting?
    @Published var confirmingDeletion = false
    private var meetingRevision = 0
    @Published var storage: StorageInfo?
    @Published var showSettings = false
    @Published var diarizationStatus: String?
    @Published var diarizationError: String?
    @Published var meetings: [Meeting] = []
    @Published var selected: String?
    @Published var segments: [Segment] = []
    @Published var matches: [Segment] = []
    @Published var query = ""
    @Published var filter = ""
    @Published var title = ""
    @Published var active: String?
    @Published var error: String?
    @Published var warning: String?
    @Published var chunkErrors: [String] = []
    @Published var busy = false
    @Published var settings = AppSettings()
    @Published var devices: [AudioDevice] = []
    func refresh() async {
        let revision = meetingRevision
        do {
            let health: Health = try await api.get("/health")
            active = health.active_meeting_id
            storage = health.storage
            let previousWarning = warning
            warning = health.recording_error ?? health.transcription_error ?? (health.transcription_worker_alive == false ? "Transcription worker stopped. See backend.log." : nil) ?? (health.resources.battery_warning ? "Battery below 20%" : (health.processing?.paused == true ? health.processing?.reason : nil))
            if warning != previousWarning {
                if let warning { Diagnostics.logger.warning("health.warning \(warning, privacy: .public)") }
                else if previousWarning != nil { Diagnostics.logger.info("health.warning_cleared") }
            }
            let updated: [Meeting] = try await api.get("/meetings")
            guard revision == meetingRevision else { return }
            meetings = updated
            if selected == nil { selected = active ?? meetings.first?.id }
            await loadTranscript()
            audioLibrary = try await api.get("/audio/storage")
        } catch { self.error = error.localizedDescription }
    }
    func loadTranscript() async {
        guard let selected else { segments = []; chunkErrors = []; diarizationStatus = nil; diarizationError = nil; review = nil; return }
        do {
            let result: Transcript = try await api.get("/meeting/" + selected)
            guard self.selected == selected else { return }
            segments = result.segments
            diarizationStatus = result.diarization_status
            diarizationError = result.diarization_error
            chunkErrors = result.chunks.compactMap { $0.error }
            let job: ReviewJob? = try await api.get("/meeting/" + selected + "/review")
            guard self.selected == selected else { return }
            review = job
        } catch { self.error = error.localizedDescription }
    }
    func toggleRecording() async {
        busy = true; defer { busy = false }
        do {
            if active == nil {
                try await api.post("/start", ["title": title.isEmpty ? "Meeting" : title])
            } else { try await api.post("/stop", [String: String]()) }
            error = nil
            await refresh()
            if let active { selected = active }
        } catch { self.error = error.localizedDescription }
    }
    func search() async {
        let revision = meetingRevision
        let text = query
        guard !text.isEmpty else { matches = []; return }
        do {
            let allowed = CharacterSet.alphanumerics
            let encoded = text.addingPercentEncoding(withAllowedCharacters: allowed) ?? ""
            let result: [Segment] = try await api.get("/search?q=" + encoded)
            if query == text && revision == meetingRevision { matches = result }
        } catch { self.error = error.localizedDescription }
    }
    var selectedMeeting: Meeting? { meetings.first { $0.id == selected } }
    func timestamp(_ segment: Segment) -> String {
        guard let meeting = meetings.first(where: { $0.id == segment.meeting_id }) else { return "—" }
        return TranscriptText.clock(start: meeting.start_time, offset: segment.start_sec)
    }
    var validInlineTitle: Bool {
        let value = inlineTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        return !busy && !value.isEmpty && value.unicodeScalars.count <= 200
    }
    var validSpeakerName: Bool {
        let value = speakerName.trimmingCharacters(in: .whitespacesAndNewlines)
        return !speakerRenameBusy && !value.isEmpty && value.unicodeScalars.count <= 120 && !value.unicodeScalars.contains { CharacterSet.controlCharacters.contains($0) }
    }
    func beginSpeakerRename(_ segment: Segment) {
        guard let speaker = segment.speaker else { return }
        speakerName = segment.displaySpeaker ?? speaker
        speakerRenameError = nil
        renamingSpeaker = SpeakerRenameTarget(meetingID: segment.meeting_id, speaker: speaker, displayName: speakerName)
    }
    func saveSpeakerName() async {
        guard let target = renamingSpeaker, validSpeakerName else { return }
        speakerRenameBusy = true; defer { speakerRenameBusy = false }
        do {
            try await api.renameSpeaker(target.meetingID, speaker: target.speaker, name: speakerName.trimmingCharacters(in: .whitespacesAndNewlines))
            meetingRevision += 1
            renamingSpeaker = nil
            await loadTranscript()
            await search()
            notify("Speaker renamed")
        } catch { speakerRenameError = error.localizedDescription }
    }
    func editTitle() {
        guard let meeting = selectedMeeting else { return }
        inlineTitle = meeting.title
        editingTitle = true
    }
    func saveInlineTitle() async {
        guard let meeting = selectedMeeting, validInlineTitle else { return }
        busy = true; defer { busy = false }
        do {
            try await api.renameMeeting(meeting.id, title: inlineTitle.trimmingCharacters(in: .whitespacesAndNewlines))
            meetingRevision += 1
            editingTitle = false
            error = nil
            await refresh()
        } catch { self.error = error.localizedDescription }
    }
    private func notify(_ message: String) {
        feedbackTask?.cancel()
        feedback = message
        feedbackTask = Task {
            try? await Task.sleep(for: .seconds(3))
            if !Task.isCancelled { feedback = nil }
        }
    }
    var canShareTranscript: Bool { selected != nil && !segments.isEmpty && segments.first?.meeting_id == selected }
    func copyTranscript() {
        guard let meeting = selectedMeeting, canShareTranscript else { return }
        let text = TranscriptText.render(meeting: meeting, segments: segments, original: showOriginal)
        NSPasteboard.general.clearContents()
        if NSPasteboard.general.setString(text, forType: .string) { notify("Transcript copied") }
        else { error = "Could not copy transcript to clipboard" }
    }
    func exportTranscript() async {
        guard let meeting = selectedMeeting, canShareTranscript, !exporting else { return }
        exporting = true; defer { exporting = false }
        // Capture the whole transcript, independently of the current text filter.
        let text = TranscriptText.render(meeting: meeting, segments: segments, original: showOriginal)
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.zip]
        panel.nameFieldStringValue = String(meeting.title.replacingOccurrences(of: "/", with: "-").replacingOccurrences(of: ":", with: "-").prefix(80)) + ".zip"
        panel.title = "Export transcript"
        let response: NSApplication.ModalResponse
        if let window = NSApp.keyWindow { response = await panel.beginSheetModal(for: window) }
        else { response = await panel.begin() }
        guard response == .OK, let destination = panel.url else { return }
        do {
            try await Task.detached { try TranscriptArchive.write(text: text, to: destination) }.value
            notify("Transcript exported")
        } catch {
            Diagnostics.failed("export transcript", error)
            self.error = error.localizedDescription
        }
    }
    func beginRename(_ meeting: Meeting) {
        error = nil
        renameTitle = meeting.title
        renamingMeeting = meeting
    }
    func requestDelete(_ meeting: Meeting) {
        deletingMeeting = meeting
        confirmingDeletion = true
    }
    func renameMeeting() async {
        guard let meeting = renamingMeeting, !busy else { return }
        busy = true; defer { busy = false }
        do {
            try await api.renameMeeting(meeting.id, title: renameTitle.trimmingCharacters(in: .whitespacesAndNewlines))
            meetingRevision += 1
            renamingMeeting = nil
            error = nil
            await refresh()
        } catch { self.error = error.localizedDescription }
    }
    func deleteMeeting(_ meeting: Meeting) async {
        guard !busy else { return }
        busy = true; defer { busy = false }
        do {
            try await api.deleteMeeting(meeting.id)
            meetingRevision += 1
            meetings.removeAll { $0.id == meeting.id }
            matches.removeAll { $0.meeting_id == meeting.id }
            if selected == meeting.id {
                selected = nil
                segments = []
                chunkErrors = []
                filter = ""
            }
            deletingMeeting = nil
            error = nil
            await refresh()
        } catch { self.error = error.localizedDescription }
    }
    func loadSettings() async {
        do {
            settings = try await api.get("/settings")
            devices = try await api.get("/devices")
        } catch { self.error = error.localizedDescription }
    }
    func saveSettings() async {
        do { try await api.save(settings); error = nil }
        catch { self.error = error.localizedDescription }
    }
    func startReview() async {
        guard let id = selected, !reviewBusy else { return }
        reviewBusy = true; defer { reviewBusy = false }
        do {
            try await api.post("/meeting/" + id + "/review", [String:String]())
            error = nil
            showReview = true
            await loadTranscript()
        } catch { self.error = error.localizedDescription }
    }
    func cancelReview() async {
        guard let id = selected else { return }
        do { try await api.post("/meeting/" + id + "/review/cancel", [String:String]()); await loadTranscript() }
        catch { self.error = error.localizedDescription }
    }
    func acceptAllSuggestions() async {
        guard let id = selected, !reviewBusy, (review?.acceptAllCount ?? 0) > 0 else { return }
        reviewBusy = true; defer { reviewBusy = false }
        do {
            try await api.post("/meeting/" + id + "/review/accept-all", [String:String]())
            meetingRevision += 1
            await loadTranscript()
            await search()
            error = nil
            notify("Suggestions accepted")
        } catch { self.error = error.localizedDescription }
    }
    func decide(_ proposal: ReviewProposal, decision: String) async {
        guard let id = selected, !reviewBusy else { return }
        reviewBusy = true; defer { reviewBusy = false }
        do {
            try await api.decideReview(id, proposal: proposal.id, decision: decision)
            meetingRevision += 1
            await loadTranscript()
            await search()
            error = nil
        } catch { self.error = error.localizedDescription }
    }
    func requestAudioCleanup(meetingID: String? = nil) {
        cleanupMeetingID = meetingID
        if showSettings || showReview {
            pendingAudioCleanup = true
            showSettings = false
            showReview = false
        } else { confirmingAudioCleanup = true }
    }
    func presentPendingAudioCleanup() {
        if pendingAudioCleanup { pendingAudioCleanup = false; confirmingAudioCleanup = true }
    }
    func cleanAudio() async {
        let path = cleanupMeetingID.map { "/meeting/" + $0 + "/audio/cleanup" } ?? "/audio/cleanup"
        do {
            try await api.post(path, [String:String]())
            audioLibrary = try await api.get("/audio/storage")
            notify("Retained audio cleaned up")
            error = nil
        } catch { self.error = error.localizedDescription }
    }
    func retry() async {
        do { try await api.post("/retry", [String: String]()); await refresh() }
        catch { self.error = error.localizedDescription }
    }
}
