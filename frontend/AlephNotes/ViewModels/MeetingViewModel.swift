import Foundation
import SwiftUI
import AppKit
import AVFoundation
import UniformTypeIdentifiers
@MainActor
final class MeetingViewModel: ObservableObject {
    let api = ApiClient()
    private var audioPlayer: AVAudioPlayer?
    var reconnectBackend: (() -> Void)?
    var restartBackend: (() -> Void)?
    var updateApp: (() -> Void)?
    @Published var updatingApp = false
    @Published var updateStatus = "Updating…"
    @Published var updateProgress = 0.0
    @Published var updateStartedAt: Date?
    @Published var updateLastOutputAt: Date?
    @Published var sourceUpdateAvailable = false
    var updateAvailable: Bool { sourceUpdateAvailable || backendVersionWarning != nil }
    @Published var backendRestarting = false
    @Published var renamingSpeaker: SpeakerRenameTarget?
    @Published var excludedSegments = 0
    @Published var speakerName = ""
    @Published var speakerRenameBusy = false
    @Published var speakerRenameError: String?
    private var pendingBatchSession: String?
    @Published var batchReview: BatchReviewRun?
    @Published var showBatchReview = false
    @Published var batchReviewBusy = false
    @Published var batchReviewError: String?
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
    @Published var exportingAudio = false
    private var feedbackTask: Task<Void, Never>?
    @Published var renamingMeeting: Meeting?
    @Published var renameTitle = ""
    @Published var deletingMeeting: Meeting?
    @Published var confirmingDeletion = false
    private var meetingRevision = 0
    @Published var processingControl: ProcessingControl?
    @Published var processingControlBusy = false
    @Published var sleepPrevention: SleepPrevention?
    @Published var processing: ProcessingState?
    @Published var storage: StorageInfo?
    @Published var showSettings = false
    @Published var settingsTab: SettingsTab = .recording
    @Published var showProcessingQueue = false
    @Published var showDebugConsole = false
    private var pendingDebugConsole = false
    @Published var diarizationStatus: String?
    @Published var diarizationError: String?
    @Published var lectureContext: LectureContext?
    @Published var processingQueue: [ProcessingQueueItem] = []
    @Published var processingMeeting: Meeting?
    @Published var processStage = "transcription"
    @Published var processingRequestBusy = false
    @Published var materialsMeeting: Meeting?
    @Published var materialsForNextSession = true
    @Published var materialDropTargeted = false
    @Published var importingMaterials = false
    @Published var showFragments = false
    @Published var showingLiveTranscript = false
    @Published var meetings: [Meeting] = []
    @Published var reorderingMeetings = false
    @Published var selected: String?
    @Published var segments: [Segment] = []
    @Published var matches: [Segment] = []
    @Published var query = ""
    @Published var filter = ""
    @Published var title = ""
    @Published var active: String?
    @Published var backendVersionWarning: String?
    @Published var queuedChunks = 0
    @Published var completedChunks = 0
    @Published var backendStarting = false
    @Published var connectionError: String?
    @Published var error: String?
    @Published var warning: String?
    @Published var chunkErrors: [String] = []
    @Published var busy = false
    @Published var recordingBusy = false
    private var recordingClickPending = false
    @Published var settings = AppSettings()
    @Published var languageBusy = false
    private var settingsLoaded = false
    @Published var devices: [AudioDevice] = []
    func refresh() async {
        guard !backendStarting else { await loadSavedSessions(); return }
        let revision = meetingRevision
        do {
            if !settingsLoaded {
                settings = try await api.get("/settings")
                settingsLoaded = true
            }
            let health: Health = try await api.get("/health")
            connectionError = nil
            backendVersionWarning = health.backend_build == BuildInfo.number ? nil : "An update is available."
            if health.processing_queue_supported == true { processingQueue = try await api.get("/processing/queue") }
            active = health.active_meeting_id
            storage = health.storage
            sleepPrevention = health.sleep_prevention
            processing = health.processing
            processingControl = health.processing_control
            let previousWarning = warning
            warning = health.recording_error ?? health.transcription_error ?? health.sleep_prevention?.error ?? health.logging_error.map { "Cannot write app.log (\($0)). Check free disk space and folder permissions." } ?? (health.transcription_worker_alive == false ? "Transcription worker stopped. See app.log." : nil) ?? (health.resources.battery_warning ? "Battery below 20%" : (health.processing?.paused == true ? health.processing?.reason : nil))
            if Diagnostics.healthWarningIdentity(warning) != Diagnostics.healthWarningIdentity(previousWarning) {
                if warning != nil { Diagnostics.event("app.health_warning", level: "WARNING") }
                else if previousWarning != nil { Diagnostics.event("app.health_warning_cleared") }
            }
            let updated: [Meeting] = try await api.get("/meetings")
            guard revision == meetingRevision else { return }
            if !reorderingMeetings { meetings = updated }
            if selected == nil { selected = active ?? meetings.first?.id }
            await loadTranscript()
            audioLibrary = try await api.get("/audio/storage")
            await refreshMaterials()
        } catch {
            self.connectionError = error.localizedDescription
            if let failure = error as? Failure, case .connection = failure { reconnectBackend?() }
        }
    }
    private func loadSavedSessions() async {
        do {
            let updated = try await SavedSessionReader().meetings()
            guard backendStarting, !reorderingMeetings else { return }
            meetings = updated
            if selected == nil { selected = meetings.first?.id }
            connectionError = "Backend is stopping previous processing. Saved sessions are available read-only; changes and recording will be available after reconnection."
            await loadTranscript()
        } catch { Diagnostics.failed("read saved sessions", error) }
    }
    func moveMeetings(from offsets: IndexSet, to destination: Int) {
        Diagnostics.action("moveMeetings")
        guard !reorderingMeetings else { return }
        meetingRevision += 1
        meetings.move(fromOffsets: offsets, toOffset: destination)
        let ids = meetings.map(\.id)
        reorderingMeetings = true
        Task {
            defer { reorderingMeetings = false }
            do {
                try await api.reorderMeetings(ids)
                meetings = try await api.get("/meetings")
                error = nil
            } catch {
                self.error = error.localizedDescription
                if let restored: [Meeting] = try? await api.get("/meetings") { meetings = restored }
            }
        }
    }
    func loadTranscript() async {
        guard let selected else { segments = []; chunkErrors = []; diarizationStatus = nil; diarizationError = nil; review = nil; return }
        if backendStarting {
            do {
                let saved = try await SavedSessionReader().segments(selected)
                guard self.selected == selected, backendStarting else { return }
                segments = saved.filter { $0.isVisible(for: selectedMeeting?.only_speaker,includeFragments:showFragments) }
                review = nil
            } catch { Diagnostics.failed("read saved transcript", error) }
            return
        }
        do {
            if showingLiveTranscript {
                let saved: [Segment] = try await api.get("/meeting/" + selected + "/live-transcript" + (showFragments ? "?include_fragments=true" : ""))
                guard self.selected == selected, showingLiveTranscript else { return }
                segments = saved.filter { $0.isVisible(for: selectedMeeting?.only_speaker,includeFragments:showFragments) }
                return
            }
            let result: Transcript = try await api.get("/meeting/" + selected + (showFragments ? "?include_fragments=true" : ""))
            guard self.selected == selected else { return }
            segments = result.segments.filter { $0.isVisible(for:selectedMeeting?.only_speaker,includeFragments:showFragments) }
            excludedSegments = result.excluded_segments ?? 0
            queuedChunks = result.chunks.filter { $0.status == "queued" }.count
            completedChunks = result.chunks.filter { $0.status == "done" }.count
            diarizationStatus = result.diarization_status
            diarizationError = result.diarization_error
            chunkErrors = result.chunks.compactMap { $0.error ?? $0.live_speaker_error }
            let job: ReviewJob? = try await api.get("/meeting/" + selected + "/review")
            guard self.selected == selected else { return }
            review = job
        } catch {
            self.connectionError = error.localizedDescription
            if let failure = error as? Failure, case .connection = failure { reconnectBackend?() }
        }
    }
    var materialTarget: String { materialsMeeting?.id ?? active ?? (materialsForNextSession ? "draft" : selected ?? "draft") }
    var materialTargetLabel: String { active != nil ? "Current recording" : materialsForNextSession ? "Next recording" : "Selected session" }
    func refreshMaterials() async {
        let target=materialTarget
        do {
            let result: LectureContext=try await api.get("/materials/"+target)
            if materialTarget == target { lectureContext=result }
        } catch { Diagnostics.failed("load lecture materials",error) }
    }
    func saveContextTerms(_ text: String) async -> Bool {
        let target = materialTarget
        let terms = text.components(separatedBy: .newlines).map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
        do {
            try await api.post("/materials/" + target + "/terms", ["terms": terms])
            error = nil
            await refreshMaterials()
            return true
        } catch { self.error = error.localizedDescription; return false }
    }
    @Published var processingStopBusy = false
    func stopRunningProcessing(_ item: ProcessingQueueItem) async {
        guard !processingStopBusy else { return }
        processingStopBusy = true
        defer { processingStopBusy = false }
        do {
            try await api.post("/processing/queue/" + item.id + "/stop", [String:String]())
            await refresh()
        } catch { self.error = error.localizedDescription }
    }

    func manageProcessingTask(_ item: ProcessingQueueItem, action: String) async throws {
        let route: String
        if action == "stop" {
            route = item.state == "running" ? "/stop?pause_queue=false" : "/cancel"
        } else {
            route = "/manage?action=" + action
        }
        try await api.post("/processing/queue/" + item.id + route, [String: String]())
        await refresh()
    }

    func cancelQueuedProcessing(_ item: ProcessingQueueItem) async {
        do {
            try await api.post("/processing/queue/" + item.id + "/cancel",[String:String]())
            await refresh()
        } catch { self.error = error.localizedDescription }
    }
    var processStageTitle: String {
        switch processStage {
        case "transcription": return "Transcribe recording"
        case "accurate": return "Refine transcript"
        case "speakers": return "Identify speakers"
        case "cycle": return "Enqueue full cycle"
        default: return "Review transcript"
        }
    }
    func requestProcessing(_ meeting: Meeting, stage: String) {
        error = nil
        processingMeeting = meeting
        processStage = stage
    }
    func enqueueProcessing(meetingID: String, stage: String) async throws {
        try await api.post("/meeting/" + meetingID + "/process?stage=" + stage, [String: String]())
        await refresh()
    }
    func runRequestedProcessing() async {
        guard let meeting = processingMeeting, !processingRequestBusy else { return }
        processingRequestBusy = true
        defer { processingRequestBusy = false }
        do {
            try await enqueueProcessing(meetingID: meeting.id, stage: processStage)
            processingMeeting = nil
            error = nil
        } catch { self.error = error.localizedDescription }
    }
    func reextractMaterial(_ item: LectureMaterial) async {
        Diagnostics.action("reextract_material",fields:["document_id":item.id])
        do { try await api.post("/material/"+item.id+"/reextract",[String:String]());await refreshMaterials() }
        catch { self.error=error.localizedDescription;Diagnostics.failed("reread lecture material",error) }
    }
    func retryMaterial(_ item: LectureMaterial) async {
        Diagnostics.action("retry_material",fields:["document_id":item.id])
        do { try await api.post("/material/"+item.id+"/retry",[String:String]());await refreshMaterials() }
        catch { self.error=error.localizedDescription;Diagnostics.failed("retry lecture material",error) }
    }
    func removeMaterial(_ item: LectureMaterial) async {
        Diagnostics.action("remove_material",fields:["count":1])
        do { try await api.removeMaterial(item.id);await refreshMaterials() }
        catch { self.error=error.localizedDescription }
    }
    func addMaterials() async {
        let panel=NSOpenPanel();panel.allowedContentTypes=[.pdf,UTType(filenameExtension:"pptx")!]
        panel.allowsMultipleSelection=true;panel.canChooseDirectories=false
        let response: NSApplication.ModalResponse
        if let window=NSApp.keyWindow { response=await panel.beginSheetModal(for:window) } else { response=await panel.begin() }
        if response == .OK { await importMaterials(panel.urls) }
    }
    func handleMaterialDrop(_ providers: [NSItemProvider]) -> Bool {
        guard !importingMaterials else { return false }
        Task {
            var urls:[URL]=[]
            for provider in providers.prefix(10) {
                let url: URL?=await withCheckedContinuation { continuation in
                    provider.loadItem(forTypeIdentifier:UTType.fileURL.identifier,options:nil) { item,_ in
                        if let url=item as? URL { continuation.resume(returning:url) }
                        else if let data=item as? Data { continuation.resume(returning:URL(dataRepresentation:data,relativeTo:nil)) }
                        else { continuation.resume(returning:nil) }
                    }
                }
                if let url { urls.append(url) }
            }
            await importMaterials(urls)
        }
        return true
    }
    private func importMaterials(_ urls: [URL]) async {
        guard !importingMaterials else { return }
        let target=materialTarget
        importingMaterials=true;defer { importingMaterials=false }
        Diagnostics.action("import_materials",fields:["count":urls.count])
        do {
            for url in urls {
                guard url.isFileURL && ["pdf","pptx"].contains(url.pathExtension.lowercased()) else { throw Failure.message("Drop PDF or PPTX files") }
                let scoped=url.startAccessingSecurityScopedResource()
                defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                let result=try await api.uploadMaterial(target,url:url)
                if materialTarget == target { lectureContext=result }
            }
            feedback="Lecture materials queued. Edit context terms, then enqueue transcription when ready."
            await refreshMaterials()
        } catch { self.error=error.localizedDescription;Diagnostics.failed("import lecture materials",error) }
    }
    func stopAudio() { audioPlayer?.stop(); audioPlayer=nil }
    func listen(_ start: Double, end: Double) async {
        guard let selected else { return }
        Diagnostics.action("listen_passage",fields:["meeting_id":selected])
        do {
            stopAudio()
            let left=max(0,start-1), right=min(max(end,start+1)+1,max(0,start-1)+45)
            let data=try await api.audioClip(selected,start:left,end:right)
            guard self.selected == selected else { return }
            audioPlayer=try AVAudioPlayer(data:data)
            audioPlayer?.play()
        } catch { self.error=error.localizedDescription }
    }
    func toggleLiveTranscript() async {
        showingLiveTranscript.toggle()
        Diagnostics.action("compare_live_transcript",fields:["enabled":showingLiveTranscript])
        await loadTranscript()
    }
    func retryAccurate(multilingual: Bool = false) async {
        guard let selected else { return }
        Diagnostics.action("retry_accurate",fields:["meeting_id":selected])
        do { try await api.post("/meeting/" + selected + "/accurate/retry" + (multilingual ? "?model=multilingual" : ""), [String:String]()); await refresh() }
        catch { self.error = error.localizedDescription }
    }
    func setProcessingPaused(_ paused: Bool) async {
        Diagnostics.action("setProcessingPaused", fields: ["paused": paused])
        guard !processingControlBusy else { return }
        processingControlBusy = true; defer { processingControlBusy = false }
        do {
            try await api.post(paused ? "/processing/pause" : "/processing/resume", [String: String]())
            error = nil
            await refresh()
        } catch { self.error = error.localizedDescription }
    }
    var recordingButtonHelp: String {
        if recordingBusy { return "A recording request is in progress." }
        if backendStarting { return "Click to check the backend connection before recording." }
        return active == nil ? "Start recording (Command–Shift–R)" : "Stop and save recording (Command–Shift–R)"
    }
    func recordingButtonPressed() {
        Diagnostics.action("recording_button_clicked", fields: ["busy":busy,"backend_starting":backendStarting,"recording_busy":recordingBusy])
        guard !recordingBusy && !recordingClickPending else { return }
        recordingClickPending = true
        Task {
            defer { recordingClickPending = false }
            if backendStarting {
                do {
                    let _: Health = try await api.get("/health",timeoutSeconds:2)
                    backendStarting = false
                } catch {
                    self.error = "Recording is unavailable while the backend reconnects. " + error.localizedDescription
                    Diagnostics.event("app.recording_blocked",level:"WARNING",fields:["reason":"backend_connecting"])
                    reconnectBackend?()
                    return
                }
            }
            if active == nil {
                guard await chooseRecordingContext() else { return }
            }
            await toggleRecording()
        }
    }
    private func chooseRecordingContext() async -> Bool {
        materialsForNextSession = true
        while active == nil {
            do {
                let draft: LectureContext = try await api.get("/materials/draft")
                let history: [LectureMaterial] = try await api.get("/material-history")
                lectureContext = draft
                let alert = NSAlert()
                alert.messageText = "Context for this recording"
                alert.informativeText = "Select lecture files or reuse saved context. Uncheck sources that do not belong to this meeting. Saved context is reused without reading the file again."
                alert.addButton(withTitle: "Start recording")
                alert.addButton(withTitle: "Add PDF/PPTX…")
                alert.addButton(withTitle: "Refresh")
                alert.addButton(withTitle: "Edit terms…")
                alert.addButton(withTitle: "Cancel")
                let rows = NSStackView()
                rows.orientation = .vertical; rows.alignment = .leading; rows.spacing = 8
                var choices: [(NSButton, LectureMaterial, Bool)] = []
                for item in draft.documents {
                    let button = NSButton(checkboxWithTitle: item.filename + " · " + item.progressLabel, target: nil, action: nil)
                    button.state = .on; rows.addArrangedSubview(button); choices.append((button,item,true))
                }
                if !history.isEmpty {
                    rows.addArrangedSubview(NSTextField(labelWithString: "Saved context history"))
                    for item in history {
                        let button = NSButton(checkboxWithTitle: item.filename + " · \(item.completed) pages", target: nil, action: nil)
                        rows.addArrangedSubview(button); choices.append((button,item,false))
                    }
                }
                if choices.isEmpty { rows.addArrangedSubview(NSTextField(labelWithString: "No lecture context selected. You can record without it.")) }
                let scroll = NSScrollView(frame: NSRect(x:0,y:0,width:520,height:240))
                scroll.hasVerticalScroller = true
                rows.frame = NSRect(x:0,y:0,width:500,height:max(240,rows.fittingSize.height))
                scroll.documentView = rows; alert.accessoryView = scroll
                NSApp.activate(ignoringOtherApps:true)
                let response = alert.runModal()
                if response == NSApplication.ModalResponse(rawValue:1004) { return false }
                for (button,item,isDraft) in choices {
                    if isDraft && button.state == .off { try await api.removeMaterial(item.id) }
                    if !isDraft && button.state == .on {
                        try await api.post("/materials/draft/reuse/" + item.id, [String:String]())
                    }
                }
                await refreshMaterials()
                if response == NSApplication.ModalResponse(rawValue:1003) {
                    let context: LectureContext = try await api.get("/materials/draft")
                    let editor = NSAlert()
                    editor.messageText = "Edit context terms"
                    editor.informativeText = "One term per line. Add terms or delete unwanted terms. Up to 80 terms, 100 characters each."
                    editor.addButton(withTitle: "Save"); editor.addButton(withTitle: "Cancel")
                    let text = NSTextView(frame: NSRect(x:0,y:0,width:500,height:240))
                    text.isRichText = false; text.font = .systemFont(ofSize:13)
                    text.string = context.terms.joined(separator:"\n")
                    let scroll = NSScrollView(frame: text.frame)
                    scroll.hasVerticalScroller = true; scroll.documentView = text
                    editor.accessoryView = scroll
                    if editor.runModal() == .alertFirstButtonReturn {
                        let terms = text.string.components(separatedBy:.newlines).map { $0.trimmingCharacters(in:.whitespacesAndNewlines) }.filter { !$0.isEmpty }
                        try await api.post("/materials/draft/terms", ["terms":terms])
                    }
                    continue
                }
                if response == .alertSecondButtonReturn { await addMaterials(); continue }
                if response == .alertFirstButtonReturn {
                    return true
                }
            } catch { self.error = error.localizedDescription; return false }
        }
        return false
    }
    func toggleRecording() async {
        Diagnostics.action("toggleRecording")
        guard !recordingBusy else { return }
        guard !backendStarting else { self.error = "The backend is reconnecting. Try recording again shortly."; return }
        recordingBusy = true
        busy = true; defer { recordingBusy = false; busy = false; Diagnostics.event("app.recording_request_finished") }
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
        Diagnostics.action("search")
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
        Diagnostics.action("beginSpeakerRename")
        guard let speaker = segment.speaker else { return }
        speakerName = segment.displaySpeaker ?? speaker
        speakerRenameError = nil
        renamingSpeaker = SpeakerRenameTarget(meetingID: segment.meeting_id, speaker: speaker, displayName: speakerName)
    }
    func selectOnlySpeaker(_ speaker: String?) async {
        guard let selected, !speakerRenameBusy else { return }
        Diagnostics.action("only_speaker",fields:["meeting_id":selected,"enabled":speaker != nil])
        speakerRenameBusy=true;defer { speakerRenameBusy=false }
        do {
            try await api.onlySpeaker(selected,speaker:speaker)
            renamingSpeaker=nil
            await refresh()
            await search()
        } catch { speakerRenameError=error.localizedDescription; self.error=error.localizedDescription }
    }
    func saveSpeakerName() async {
        Diagnostics.action("saveSpeakerName")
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
        Diagnostics.action("editTitle")
        guard let meeting = selectedMeeting else { return }
        inlineTitle = meeting.title
        editingTitle = true
    }
    func saveInlineTitle() async {
        Diagnostics.action("saveInlineTitle")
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
        Diagnostics.action("copyTranscript")
        guard let meeting = selectedMeeting, canShareTranscript else { return }
        let text = TranscriptText.render(meeting: meeting, segments: segments, original: showOriginal, includeFragments: showFragments, version: showingLiveTranscript ? "Original live pass" : (meeting.accurate_status == "done" ? "Accurate pass" : nil))
        NSPasteboard.general.clearContents()
        if NSPasteboard.general.setString(text, forType: .string) { notify("Transcript copied") }
        else { error = "Could not copy transcript to clipboard"; Diagnostics.event("app.clipboard_failed", level: "ERROR") }
    }
    func saveNotes(_ id: String, notes: String) async -> Bool {
        do {
            let updated: Meeting = try await api.saveNotes(id, notes: notes)
            if let index = meetings.firstIndex(where: { $0.id == id }) { meetings[index] = updated }
            if materialTarget == id { await refreshMaterials() }
            error = nil
            notify("Recording notes saved")
            return true
        } catch {
            self.error = "Could not save recording notes: " + error.localizedDescription
            return false
        }
    }
    func exportAudio(_ meeting: Meeting) async {
        guard !exportingAudio, active != meeting.id else { return }
        Diagnostics.action("exportAudio")
        error = nil
        exportingAudio = true
        defer { exportingAudio = false }
        do {
            let panel = NSSavePanel()
            panel.allowedContentTypes = [UTType(filenameExtension: "flac") ?? .audio]
            panel.nameFieldStringValue = String(meeting.title.replacingOccurrences(of: "/", with: "-").replacingOccurrences(of: ":", with: "-").prefix(80)) + ".flac"
            panel.title = "Export session audio"
            panel.message = "Merge all session audio into one lossless compressed FLAC file, no larger than the source audio."
            let response: NSApplication.ModalResponse
            if let window = NSApp.keyWindow { response = await panel.beginSheetModal(for: window) }
            else { response = await panel.begin() }
            guard response == .OK, let destination = panel.url else { return }
            feedbackTask?.cancel()
            feedback = "Exporting audio…"
            try await api.exportAudio(meeting.id, to: destination)
            notify("Audio exported: " + destination.lastPathComponent)
        } catch {
            feedback = nil
            Diagnostics.failed("export audio", error)
            self.error = "Could not export session audio: " + error.localizedDescription
        }
    }
    var audioFolderURL: URL {
        let root = ProcessInfo.processInfo.environment["ALEPH_DATA_DIR"] ?? "~/Library/Application Support/AlephNotes"
        return URL(fileURLWithPath: (root as NSString).expandingTildeInPath, isDirectory: true)
            .appendingPathComponent("audio", isDirectory: true)
    }
    var workspaceAudioHelp: String {
        let details: String
        if let library = audioLibrary {
            let size = ByteCountFormatter.string(fromByteCount: library.total_bytes, countStyle: .file)
            let count = library.meetings.filter { $0.bytes > 0 }.count
            details = "Size: \(size)\nRecordings with saved audio: \(count)"
        } else {
            details = "Size and recording count: loading…"
        }
        return "Location: \(audioFolderURL.path)\n\(details)\n\nClick to open in Finder.\nRight-click for Recording settings."
    }
    func openWorkspaceAudioFolder() {
        Diagnostics.action("open_workspace_audio_folder")
        do {
            try FileManager.default.createDirectory(at: audioFolderURL, withIntermediateDirectories: true)
            guard NSWorkspace.shared.open(audioFolderURL) else {
                throw Failure.message("Finder could not open the audio folder.")
            }
        } catch {
            Diagnostics.failed("open workspace audio folder", error)
            self.error = error.localizedDescription
        }
    }
    func openRecordingSettings() {
        settingsTab = .recording
        renamingMeeting = nil
        showSettings = true
    }
    func openAudioFolder(_ meeting: Meeting) async {
        Diagnostics.action("openAudioFolder")
        error = nil
        let root = ProcessInfo.processInfo.environment["ALEPH_DATA_DIR"] ?? "~/Library/Application Support/AlephNotes"
        let folder = URL(fileURLWithPath: (root as NSString).expandingTildeInPath, isDirectory: true)
            .appendingPathComponent("audio", isDirectory: true)
            .appendingPathComponent(meeting.id, isDirectory: true)
        do {
            let files = try await Task.detached {
                guard FileManager.default.fileExists(atPath: folder.path) else { return [URL]() }
                return try FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: [.isRegularFileKey])
                    .filter {
                        guard ["flac", "wav"].contains($0.pathExtension.lowercased()) else { return false }
                        return try $0.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile == true
                    }
                    .sorted { $0.lastPathComponent < $1.lastPathComponent }
            }.value
            guard let first = files.first else {
                error = active == meeting.id
                    ? "No saved audio files yet for “\(meeting.title)”. Try again after the first recording chunk is saved."
                    : "No retained audio files are available for “\(meeting.title)”. They may have been cleaned up."
                return
            }
            NSWorkspace.shared.activateFileViewerSelecting(files)
            let names = files.count == 1 ? first.lastPathComponent : "\(first.lastPathComponent) – \(files.last!.lastPathComponent) (\(files.count) files)"
            notify("Audio files: " + names)
        } catch {
            Diagnostics.failed("open audio folder", error)
            self.error = "Could not open the audio folder: " + error.localizedDescription
        }
    }
    func exportTranscript() async {
        Diagnostics.action("exportTranscript")
        guard let meeting = selectedMeeting, canShareTranscript, !exporting else { return }
        exporting = true; defer { exporting = false }
        // Capture the whole transcript, independently of the current text filter.
        let text = TranscriptText.render(meeting: meeting, segments: segments, original: showOriginal, includeFragments: showFragments, version: showingLiveTranscript ? "Original live pass" : (meeting.accurate_status == "done" ? "Accurate pass" : nil))
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.zip]
        panel.nameFieldStringValue = String(meeting.title.replacingOccurrences(of: "/", with: "-").replacingOccurrences(of: ":", with: "-").prefix(80)) + ".zip"
        panel.title = "Export transcript"
        let response: NSApplication.ModalResponse
        if let window = NSApp.keyWindow { response = await panel.beginSheetModal(for: window) }
        else { response = await panel.begin() }
        guard response == .OK, let destination = panel.url else { Diagnostics.action("export_cancelled"); return }
        do {
            try await Task.detached { try TranscriptArchive.write(text: text, to: destination) }.value
            notify("Transcript exported")
        } catch {
            Diagnostics.failed("export transcript", error)
            self.error = error.localizedDescription
        }
    }
    func beginRename(_ meeting: Meeting) {
        Diagnostics.action("beginRename")
        error = nil
        renameTitle = meeting.title
        renamingMeeting = meeting
    }
    func requestDelete(_ meeting: Meeting) {
        Diagnostics.action("requestDelete")
        deletingMeeting = meeting
        confirmingDeletion = true
    }
    func renameMeeting() async {
        Diagnostics.action("renameMeeting")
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
        Diagnostics.action("deleteMeeting")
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
    func openDebugConsole() {
        Diagnostics.action("openDebugConsole")
        pendingBatchSession = nil
        if showSettings || showReview || showBatchReview {
            pendingDebugConsole = true
            showSettings = false; showReview = false; showBatchReview = false
        } else { showDebugConsole = true }
    }
    func loadSettings() async {
        guard !backendStarting else { return }
        do {
            settings = try await api.get("/settings")
            devices = try await api.get("/devices")
        } catch { self.error = error.localizedDescription }
    }
    func setLanguage(_ language: String) async {
        Diagnostics.action("setLanguage", fields: ["language": language])
        guard !languageBusy, language != settings.language else { return }
        languageBusy = true; defer { languageBusy = false }
        do {
            try await api.setLanguage(language)
            settings.language = language
            error = nil
        } catch { self.error = error.localizedDescription }
    }
    func installedReviewModels() async throws -> [String] {
        try await api.get("/settings/review/models")
    }
    func testReview(openAIKey: String?, deepSeekKey: String?) async throws -> String {
        var draft = settings
        draft.openai_api_key = openAIKey
        draft.deepseek_api_key = deepSeekKey
        return try await api.testReview(draft)
    }
    func saveSettings(openAIKey: String? = nil, deepSeekKey: String? = nil) async {
        Diagnostics.action("saveSettings")
        do {
            var draft = settings
            draft.openai_api_key = openAIKey
            draft.deepseek_api_key = deepSeekKey
            try await api.save(draft)
            if let openAIKey { settings.openai_key_saved = !openAIKey.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
            if let deepSeekKey { settings.deepseek_key_saved = !deepSeekKey.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
            error = nil
            showSettings = false
        }
        catch { self.error = error.localizedDescription }
    }
    func openBatchReview() async {
        Diagnostics.action("openBatchReview")
        showReview = false
        showSettings = false
        showBatchReview = true
        guard !batchReviewBusy else { return }
        batchReviewBusy = true; defer { batchReviewBusy = false }
        do {
            try await api.post("/reviews/batch", [String: String]())
            batchReview = try await api.get("/reviews/batch")
            batchReviewError = nil
        } catch { batchReviewError = error.localizedDescription }
    }
    func loadBatchReview() async {
        do {
            batchReview = try await api.get("/reviews/batch")
            batchReviewError = nil
        } catch { batchReviewError = error.localizedDescription }
    }
    func openBatchSession(_ id: String) async {
        Diagnostics.action("openBatchSession")
        pendingBatchSession = id
        showBatchReview = false
    }
    func batchReviewDismissed() {
        guard let id = pendingBatchSession else { presentPendingAudioCleanup(); return }
        pendingBatchSession = nil
        Task {
            selected = id
            await loadTranscript()
            if selected == id { showReview = true }
        }
    }
    func startReview() async {
        Diagnostics.action("startReview")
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
        Diagnostics.action("cancelReview")
        guard let id = selected else { return }
        do { try await api.post("/meeting/" + id + "/review/cancel", [String:String]()); await loadTranscript() }
        catch { self.error = error.localizedDescription }
    }
    func acceptAllSuggestions() async {
        Diagnostics.action("acceptAllSuggestions")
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
        Diagnostics.action("decide")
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
        Diagnostics.action("requestAudioCleanup")
        cleanupMeetingID = meetingID
        if showSettings || showReview || showBatchReview || showDebugConsole {
            pendingAudioCleanup = true
            showSettings = false
            showReview = false
            showBatchReview = false
            showDebugConsole = false
        } else { confirmingAudioCleanup = true }
    }
    func presentPendingAudioCleanup() {
        if pendingDebugConsole { pendingDebugConsole = false; showDebugConsole = true; return }
        if pendingAudioCleanup { pendingAudioCleanup = false; confirmingAudioCleanup = true }
    }
    func cleanAudio() async {
        Diagnostics.action("cleanAudio")
        let path = cleanupMeetingID.map { "/meeting/" + $0 + "/audio/cleanup" } ?? "/audio/cleanup"
        do {
            try await api.post(path, [String:String]())
            audioLibrary = try await api.get("/audio/storage")
            notify("Retained audio cleaned up")
            error = nil
        } catch { self.error = error.localizedDescription }
    }
    func retry() async {
        Diagnostics.action("retry")
        do { try await api.post("/retry", [String: String]()); await refresh() }
        catch { self.error = error.localizedDescription }
    }
}
