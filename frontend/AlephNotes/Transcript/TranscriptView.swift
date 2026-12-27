import SwiftUI
import UniformTypeIdentifiers

private final class TranscriptLayoutState: ObservableObject {
    @Published var sidebarVisible = true
    @Published var notesMeeting: Meeting?
}

struct TranscriptView: View {
    @EnvironmentObject var model: MeetingViewModel
    @StateObject private var layout = TranscriptLayoutState()
    private var validRename: Bool {
        let title = model.renameTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        return !model.busy && !title.isEmpty && title.unicodeScalars.count <= 200
    }
    private var mainContent: some View {
        GeometryReader { geometry in
            HSplitView {
                if layout.sidebarVisible { sidebar }

                VStack(alignment: .leading, spacing: 20) {
                    ViewThatFits(in: .vertical) {
                        VStack(alignment: .leading, spacing: 20) { header; UpdateProgressView(); notices }
                        ScrollView {
                            VStack(alignment: .leading, spacing: 20) { header; UpdateProgressView(); notices }
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }.frame(maxHeight: max(160, geometry.size.height * 0.6), alignment: .top)
                    transcript
                    HStack(spacing: 6) {
                        Image(systemName: "lock.shield")
                        Text("On your Mac")
                        LanguagePicker().frame(maxWidth: 260)
                        Spacer()
                        if let feedback = model.feedback, !model.backendStarting { Label(feedback, systemImage: "checkmark.circle.fill").foregroundStyle(AlephTheme.accent) }
                    }.font(.caption).foregroundStyle(AlephTheme.secondary)
                }.padding(28)
                    .frame(minHeight: 0, maxHeight: .infinity, alignment: .top)
                    .background(AlephTheme.background)
            }
            .frame(width: geometry.size.width, height: geometry.size.height, alignment: .top)
            .clipped()
        }
        .safeAreaInset(edge: .top, spacing: 0) { PomodoroBanner() }
        .background(AlephTheme.background)
        .background(WindowContentLayout())
        .toolbar {
            ToolbarItem(placement: .primaryAction) { UpdateAppButton() }
            ToolbarItem(placement: .primaryAction) { PomodoroToolbar() }
            ToolbarItem(placement: .navigation) {
                Button("Toggle sidebar", systemImage: "sidebar.left") { layout.sidebarVisible.toggle() }
            }
        }
        .onChange(of: model.selected) { _, id in Diagnostics.action("session_selected", fields: ["meeting_id": id ?? "none"]) }
        .onChange(of: model.showSettings) { _, value in Diagnostics.action("settings_dialog", fields: ["enabled": value]) }
        .onChange(of: model.showDebugConsole) { _, value in Diagnostics.action("debug_dialog", fields: ["enabled": value]) }
        .onChange(of: model.showReview) { _, value in Diagnostics.action("review_dialog", fields: ["enabled": value]) }
        .onChange(of: model.showBatchReview) { _, value in Diagnostics.action("batch_dialog", fields: ["enabled": value]) }
        .onChange(of: model.showOriginal) { _, value in Diagnostics.action("original_transcript_view", fields: ["enabled": value]) }
        .onChange(of: model.editingTitle) { _, value in Diagnostics.action("title_editor", fields: ["enabled": value]) }
        .onChange(of: model.renamingMeeting != nil) { _, value in Diagnostics.action("rename_dialog", fields: ["enabled": value]) }
        .onChange(of: model.renamingSpeaker != nil) { _, value in Diagnostics.action("speaker_dialog", fields: ["enabled": value]) }
        .onChange(of: model.confirmingDeletion) { _, value in Diagnostics.action("delete_confirmation", fields: ["enabled": value]) }
        .alephAppearance()
    }

    var body: some View {
        mainContent
        .sheet(item: $model.processingMeeting) { meeting in processingDialog(meeting) }
        .sheet(item: $model.materialsMeeting, onDismiss: { model.presentPendingAudioCleanup() }) { meeting in materialsDialog(meeting) }
        .sheet(isPresented: $model.showDebugConsole, onDismiss: { model.presentPendingAudioCleanup() }) { DebugConsoleView().environmentObject(model).alephPresentation() }
        .sheet(isPresented: $model.showBatchReview, onDismiss: { model.batchReviewDismissed() }) { BatchReviewPanel().environmentObject(model).alephPresentation() }
        .sheet(isPresented: $model.showReview, onDismiss: { model.presentPendingAudioCleanup() }) { ReviewPanel().environmentObject(model).alephPresentation() }
        .disabled(model.showProcessingQueue)
        .accessibilityHidden(model.showProcessingQueue)
        .overlay { queueOverlay }
        .sheet(isPresented: $model.showSettings, onDismiss: { model.presentPendingAudioCleanup() }) {
            SettingsView().environmentObject(model).alephPresentation()
        }
        .sheet(item: $model.renamingSpeaker) { target in speakerDialog(target) }
        .sheet(item: $model.renamingMeeting) { _ in renameDialog }
        .alert("Delete meeting?", isPresented: $model.confirmingDeletion, presenting: model.deletingMeeting) { meeting in
            Button("Delete", role: .destructive) { Task { await model.deleteMeeting(meeting) } }
            Button("Cancel", role: .cancel) { model.deletingMeeting = nil }
        } message: { meeting in
            Text("Delete “\(meeting.title)” and its transcript, attached materials and retained audio? This cannot be undone.")
        }
        .alert("Delete retained audio?", isPresented: $model.confirmingAudioCleanup) {
            Button("Delete audio", role: .destructive) { Task { await model.cleanAudio() } }
            Button("Cancel", role: .cancel) { }
        } message: {
            Text("This permanently removes eligible retained recordings. Transcripts and review decisions stay intact. Audio needed by recording, processing or review is excluded.")
        }
        .onChange(of: model.selected) { _, _ in
            model.stopAudio()
            model.showingLiveTranscript = false
            model.editingTitle = false
            model.review = nil
            model.showOriginal = false
            model.feedback = nil
            model.segments = []
            Task { await model.loadTranscript() }
        }
    }

    @ViewBuilder private var queueOverlay: some View {
        if model.showProcessingQueue {
            ZStack {
                Color.black.opacity(0.25).ignoresSafeArea()
                ProcessingQueueView().environmentObject(model)
                    .alephAppearance()
                    .clipShape(RoundedRectangle(cornerRadius: 14))
                    .shadow(radius: 20)
                    .padding(24)
            }
            .onExitCommand { model.showProcessingQueue = false }
        }
    }

    private func processingDialog(_ meeting: Meeting) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 10) {
                DialogCloseButton(enabled: !model.processingRequestBusy).frame(width: 16, height: 16)
                Text(model.processStageTitle).font(.title2.bold())
            }
            Text(meeting.title).font(.headline)
            if model.processStage == "cycle" {
                Text("1. Transcribe    2. Identify speakers    3. Review")
                    .font(.callout.weight(.semibold))
                Text("Each step starts after the previous one succeeds.")
                    .font(.callout).foregroundStyle(AlephTheme.secondary)
            }
            Text("Runs in queue order using the context available when processing starts. Existing transcript and review results are archived locally before reprocessing; regenerated passages replace the displayed transcript as each chunk finishes. Retained audio and context files are kept.").font(.callout).foregroundStyle(AlephTheme.secondary)
            if let error = model.error { Text(error).font(.caption).foregroundStyle(AlephTheme.danger) }
            HStack {
                Spacer()
                Button("Cancel") { model.processingMeeting = nil }.disabled(model.processingRequestBusy)
                Button(model.processingRequestBusy ? "Adding…" : "Add to queue") { Task { await model.runRequestedProcessing() } }
                    .keyboardShortcut(.defaultAction).disabled(model.processingRequestBusy || model.active != nil || model.backendStarting)
            }
        }.padding(24).frame(width: 500).alephPresentation().interactiveDismissDisabled(model.processingRequestBusy)
    }

    private func materialsDialog(_ meeting: Meeting) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 10) {
                DialogCloseButton(enabled: !model.importingMaterials).frame(width: 16, height: 16)
                Text("Lecture materials").font(.headline)
            }
            Text(meeting.title).font(.subheadline).foregroundStyle(AlephTheme.secondary)
            ScrollView {
                LectureMaterialsView().environmentObject(model)
            }.frame(maxHeight: .infinity)
            if let error = model.error { Text(error).font(.caption).foregroundStyle(AlephTheme.danger).textSelection(.enabled) }
            HStack {
                Spacer()
                Button("Done") { model.materialsMeeting = nil }
                    .disabled(model.importingMaterials)
            }
        }.padding(24).frame(width: 680, height: 460)
            .alephPresentation().interactiveDismissDisabled(model.importingMaterials)
            .onDrop(of: [UTType.fileURL], isTargeted: $model.materialDropTargeted, perform: model.handleMaterialDrop)
            .task { await model.refreshMaterials() }
    }

    private func speakerDialog(_ target: SpeakerRenameTarget) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 10) {
                DialogCloseButton(enabled: !model.speakerRenameBusy).frame(width: 16, height: 16)
                Label("Speaker", systemImage: "person.crop.circle.badge.checkmark").font(.headline)
            }
            Text("Update every passage for this speaker in this meeting.").font(.callout).foregroundStyle(AlephTheme.secondary)
            Button(model.selectedMeeting?.only_speaker == target.speaker ? "Show all speakers" : "Only this speaker") {
                Task { await model.selectOnlySpeaker(model.selectedMeeting?.only_speaker == target.speaker ? nil : target.speaker) }
            }.disabled(model.speakerRenameBusy)
            Text("Other identified speakers are hidden from the transcript and exports. Unidentified or uncertain speech stays visible. Original audio and text are preserved.").font(.caption).foregroundStyle(AlephTheme.secondary)
            TextField("Speaker name", text: $model.speakerName).textFieldStyle(.roundedBorder)
                .onSubmit { if model.validSpeakerName { Task { await model.saveSpeakerName() } } }
            if let error = model.speakerRenameError { Text(error).foregroundStyle(AlephTheme.danger).font(.caption) }
            HStack {
                Button("Use \(target.speaker)") { model.speakerName = target.speaker }.disabled(model.speakerRenameBusy)
                Spacer()
                Button("Cancel") { model.renamingSpeaker = nil }.disabled(model.speakerRenameBusy)
                Button("Save") { Task { await model.saveSpeakerName() } }.keyboardShortcut(.defaultAction).disabled(!model.validSpeakerName)
            }
        }.padding(24).frame(width: 440).alephPresentation().interactiveDismissDisabled(model.speakerRenameBusy)
    }

    private var renameDialog: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 10) {
                DialogCloseButton(enabled: !model.busy).frame(width: 16, height: 16)
                Label("Rename meeting", systemImage: "pencil").font(.headline)
            }
            TextField("Meeting title", text: $model.renameTitle).textFieldStyle(.roundedBorder)
                .onSubmit { if validRename { Task { await model.renameMeeting() } } }
            if let error = model.error { Text(error).foregroundStyle(AlephTheme.danger).textSelection(.enabled) }
            HStack {
                Spacer()
                Button("Cancel") { model.renamingMeeting = nil }.disabled(model.busy || model.backendStarting)
                Button("Save") { Task { await model.renameMeeting() } }
                    .keyboardShortcut(.defaultAction).disabled(!validRename)
            }
        }.padding(24).frame(width: 400).alephPresentation().interactiveDismissDisabled(model.busy)
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 10) {
                Image(systemName: "waveform").font(.title2).foregroundStyle(.white)
                    .frame(width: 40, height: 40).background(AlephTheme.brand, in: RoundedRectangle(cornerRadius: 12))
                VStack(alignment: .leading, spacing: 3) {
                    Text("Aleph Notes").font(.system(.headline, design: .rounded))
                    Text("YOUR MEETING LIBRARY").font(.system(size: 9, weight: .semibold)).tracking(1).foregroundStyle(AlephTheme.secondary)
                }
                Spacer()
            }.padding(20)
            HStack {
                Text("MEETINGS").font(.caption2.weight(.semibold)).tracking(1)
                Spacer()
                Text("\(model.meetings.count)").monospacedDigit()
            }.foregroundStyle(AlephTheme.secondary).padding(.horizontal, 20).padding(.bottom, 6)
            List(selection: $model.selected) {
                ForEach(model.meetings) { meeting in
                HStack(spacing: 10) {
                    Image(systemName: model.active == meeting.id ? "record.circle.fill" : "text.alignright")
                        .foregroundStyle(model.active == meeting.id ? AlephTheme.danger : AlephTheme.accent)
                    VStack(alignment: .leading, spacing: 5) {
                        Text(meeting.title).font(.system(.body, design: .rounded).weight(.medium)).foregroundStyle(AlephTheme.text).lineLimit(1)
                        Text(TranscriptText.meetingDate(meeting.start_time)).font(.caption2).foregroundStyle(AlephTheme.secondary).lineLimit(1)
                        if let state = meeting.processing {
                            VStack(alignment: .leading, spacing: 4) {
                                if state.is_active == true {
                                    Label("ACTIVE NOW", systemImage: "waveform")
                                        .font(.system(size: 9, weight: .bold)).foregroundStyle(AlephTheme.accent)
                                        .fixedSize()
                                }
                                Text(state.label)
                                    .font(.system(size: 10, weight: .medium))
                                    .foregroundStyle(state.state == "recording" || state.state == "failed" ? AlephTheme.danger : AlephTheme.accent)
                                    .padding(.horizontal, 7).padding(.vertical, 3)
                                    .background((state.state == "recording" || state.state == "failed" ? AlephTheme.danger : AlephTheme.accent).opacity(0.12), in: Capsule())
                            }.help(state.detail)
                            if state.is_active == true && (state.state == "recording" || state.state == "paused"), let operation = state.activity_label {
                                Text(operation).font(.caption2.weight(.semibold)).foregroundStyle(AlephTheme.accent)
                            }
                            if let phase = state.phase_text {
                                Text(phase).font(.system(size: 10)).foregroundStyle(AlephTheme.secondary)
                            }
                            if let counter = state.progress_text {
                                Text(counter).font(.caption2.weight(state.is_active == true ? .semibold : .regular)).monospacedDigit()
                                    .foregroundStyle(state.is_active == true ? AlephTheme.text : AlephTheme.secondary)
                                    .accessibilityLabel("\(state.label): \(counter)")
                            } else if let pending = state.progress_pending {
                                Text(pending).font(.caption2).foregroundStyle(AlephTheme.secondary)
                            }
                            if let step = state.step_text {
                                Text(step).font(.system(size: 10)).foregroundStyle(AlephTheme.secondary)
                            }
                            if state.shows_progress {
                                if let progress = state.progress {
                                    ProgressView(value: progress).tint(AlephTheme.accent).help(state.detail)
                                } else {
                                    ProgressView().progressViewStyle(.linear).controlSize(.mini).help(state.detail)
                                }
                            }
                        }

                    }
                    Spacer(minLength: 0)
                    Menu {
                        meetingActions(meeting)
                    } label: { Image(systemName: "ellipsis").frame(width: 18, height: 24) }
                    .menuStyle(.borderlessButton).fixedSize().help("Meeting actions")
                }.padding(.vertical, 8).padding(.horizontal, 5)
                    .background((meeting.processing?.is_active == true ? AlephTheme.accent.opacity(0.08) : Color.clear), in: RoundedRectangle(cornerRadius: 8))
                    .overlay {
                        RoundedRectangle(cornerRadius: 8)
                            .stroke(meeting.processing?.is_active == true ? AlephTheme.accent.opacity(0.65) : Color.clear, lineWidth: 1.5)
                            .allowsHitTesting(false)
                    }
                    .tag(meeting.id)
                    .contextMenu { meetingActions(meeting) }
                    .onTapGesture(count: 2) { model.beginRename(meeting) }
                }.onMove(perform: model.moveMeetings).moveDisabled(model.reorderingMeetings || model.backendStarting)
            }.frame(minHeight: 0, maxHeight: .infinity).listStyle(.sidebar).scrollContentBackground(.hidden).help("Drag sessions to reorder. Review All follows this order.")
            Divider().padding(.horizontal)
            SearchView().padding(16)
            HStack {
                WorkspaceAudioLink(help: model.workspaceAudioHelp,
                                   openFolder: model.openWorkspaceAudioFolder,
                                   openRecordingSettings: model.openRecordingSettings)
                    .frame(minWidth: 130, minHeight: 36)
                Spacer()
                Button { model.showProcessingQueue = true } label: {
                    Image(systemName: "list.bullet.rectangle")
                        .font(.system(size: 19, weight: .medium)).frame(width: 36, height: 36).contentShape(Rectangle())
                }
                .buttonStyle(.borderless).help("Open processing queue — view and manage queued work")
                .accessibilityLabel("Processing queue")
                Button { model.showSettings = true } label: {
                    Image(systemName: "gearshape")
                        .font(.system(size: 19, weight: .medium)).frame(width: 36, height: 36).contentShape(Rectangle())
                }
                .buttonStyle(.borderless).help("Open settings — configure recording and transcription")
                .accessibilityLabel("Settings")
            }.font(.caption).foregroundStyle(AlephTheme.secondary).padding(18)
        }.frame(minHeight: 0, maxHeight: .infinity, alignment: .top).foregroundStyle(AlephTheme.text).frame(minWidth: 260, idealWidth: 290, maxWidth: 360).background(AlephTheme.sidebar)
    }

    @ViewBuilder private func meetingActions(_ meeting: Meeting) -> some View {
        Button("Transcribe / transcribe again…", systemImage: "waveform") { model.error = nil; model.requestProcessing(meeting, stage: "transcription") }
            .disabled(model.active != nil || model.backendStarting || model.processingRequestBusy)
        Button("Refine transcript…", systemImage: "text.magnifyingglass") { model.error = nil; model.requestProcessing(meeting, stage: "accurate") }
            .disabled(model.active != nil || model.backendStarting || model.processingRequestBusy)
        Button("Identify speakers…", systemImage: "person.2") { model.error = nil; model.requestProcessing(meeting, stage: "speakers") }
            .disabled(model.active != nil || model.backendStarting || model.processingRequestBusy)
        Button("Queue review…", systemImage: "text.badge.checkmark") { model.error = nil; model.requestProcessing(meeting, stage: "review") }
            .disabled(model.active != nil || model.backendStarting || model.processingRequestBusy)
        Button("Enqueue full cycle…", systemImage: "list.bullet.rectangle") {
            model.requestProcessing(meeting, stage: "cycle")
        }
        .disabled(model.active != nil || model.backendStarting || model.processingRequestBusy)
        Divider()
        Button("Lecture materials…", systemImage: "doc.text.magnifyingglass") {
            model.lectureContext = nil
            model.error = nil
            model.materialsMeeting = meeting
        }.disabled(model.backendStarting || model.importingMaterials)
        Button("Open Audio Folder", systemImage: "folder") { Task { await model.openAudioFolder(meeting) } }
        Button(model.exportingAudio ? "Exporting Audio…" : "Export Audio…", systemImage: "waveform") { Task { await model.exportAudio(meeting) } }
            .disabled(model.exportingAudio || model.backendStarting || model.active == meeting.id)
        Button("Rename…", systemImage: "pencil") { model.beginRename(meeting) }.disabled(model.busy || model.backendStarting)
        Button("Delete…", systemImage: "trash", role: .destructive) { model.requestDelete(meeting) }
            .disabled(model.busy || model.backendStarting || model.active == meeting.id)
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Label(model.active == nil ? "PRIVATE TRANSCRIPTS" : "RECORDING", systemImage: model.active == nil ? "lock.fill" : "record.circle.fill")
                    .font(.caption2.weight(.bold)).tracking(1).foregroundStyle(model.active == nil ? AlephTheme.accent : AlephTheme.danger)
                Spacer()
                RecordingButton(title: model.recordingBusy ? "Please wait…" : (model.active == nil ? "Start recording" : "Stop recording"),
                                enabled: !model.recordingBusy, recording: model.active != nil,
                                help: model.recordingButtonHelp, action: model.recordingButtonPressed)
                    .frame(width: 185, height: 36)
            }
            if let meeting = model.selectedMeeting {
                if model.editingTitle {
                    HStack {
                        TitleTextField(text: $model.inlineTitle, enabled: !model.busy && !model.backendStarting,
                            onCommit: { Task { await model.saveInlineTitle() } },
                            onCancel: { if !model.busy { model.editingTitle = false } })
                            .frame(minHeight: 48)
                        Button { Task { await model.saveInlineTitle() } } label: { Image(systemName: "checkmark") }.disabled(!model.validInlineTitle)
                        Button { model.editingTitle = false } label: { Image(systemName: "xmark") }.disabled(model.busy || model.backendStarting)
                    }
                } else {
                    Button { model.editTitle() } label: {
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            Text(meeting.title).font(.system(size: 30, weight: .semibold, design: .rounded)).lineLimit(2)
                            Image(systemName: "pencil").font(.body).foregroundStyle(AlephTheme.secondary)
                        }.foregroundStyle(AlephTheme.text)
                    }.buttonStyle(.plain).disabled(model.busy || model.backendStarting).help("Click to edit meeting title")
                }
                HStack(spacing: 10) {
                    Label(TranscriptText.meetingDate(meeting.start_time), systemImage: "calendar")
                    Text("·")
                    Text("\(model.segments.count) passages")
                    Spacer(minLength: 0)
                }.font(.callout).foregroundStyle(AlephTheme.secondary)
                SessionActionGrid(meeting: meeting) { layout.notesMeeting = meeting }
                    .sheet(item: $layout.notesMeeting) { meeting in
                        RecordingNotesView(meeting: meeting).alephPresentation()
                    }
            } else {
                Text("A little more clarity.").font(.system(size: 30, weight: .semibold, design: .rounded))
                Text("Record a meeting. Keep every word on your Mac.").foregroundStyle(AlephTheme.secondary)
            }
            HStack(spacing: 8) {
                Image(systemName: "pencil.line").foregroundStyle(AlephTheme.secondary)
                TextField("Optional title for your next recording", text: $model.title).textFieldStyle(.plain)
            }.font(.callout).padding(11).background(AlephTheme.surface, in: RoundedRectangle(cornerRadius: 10))
        }
    }

    private var notices: some View {
        VStack(alignment: .leading, spacing: 8) {
            if model.backendStarting {
                HStack { ProgressView().controlSize(.small); Text(model.feedback ?? "Connecting to backend…") }.font(.callout)
                Text("Saved sessions can be selected and read while waiting. Editing and recording require the backend to reconnect.").font(.caption).foregroundStyle(AlephTheme.secondary)
            }
            if let only = model.selectedMeeting?.only_speaker {
                HStack {
                    Notice(text: "Only \(model.segments.first(where: { $0.speaker == only })?.displaySpeaker ?? only) · \(model.excludedSegments) passages hidden. Uncertain speech remains visible.", symbol: "person.crop.circle.badge.checkmark", color: AlephTheme.accent)
                    Button("Show all") { Task { await model.selectOnlySpeaker(nil) } }.disabled(model.speakerRenameBusy)
                }
            }
            if model.showingLiveTranscript { Notice(text: "Original live transcription for comparison. Switch back to the accurate transcript to review corrections.", symbol: "clock.arrow.circlepath", color: AlephTheme.accent) }
            if model.selectedMeeting?.accurate_status == "failed" {
                Notice(text: model.selectedMeeting?.accurate_error ?? "Accurate transcription failed; live transcript preserved.", symbol: "exclamationmark.triangle", color: .orange)
                if ["hebrew","hebrew_large"].contains(model.selectedMeeting?.transcription_model ?? "") {
                    Button("Retry with cached multilingual model") { Task { await model.retryAccurate(multilingual: true) } }.disabled(model.backendStarting)
                }
                Button("Retry accurate pass") { Task { await model.retryAccurate() } }.disabled(model.backendStarting)
            }
            if let running = model.processingQueue.first(where: { $0.state == "running" }) {
                Button(running.stage == "transcription" ? "Stop transcription · " + (running.engine == "mlx" ? "MLX" : "CPU") : "Stop processing", systemImage: "stop.circle") {
                    Task { await model.stopRunningProcessing(running) }
                }.disabled(model.processingStopBusy || model.backendStarting)
                    .help("Stop at the next saved boundary and pause waiting items.")
            }
            if model.processingQueue.contains(where: { $0.state == "stopping" }) {
                Label("Stopping processing after the current operation saves", systemImage: "stop.circle")
                    .font(.callout).foregroundStyle(AlephTheme.secondary)
            }
            if !model.processingQueue.isEmpty {
                DisclosureGroup("Processing queue · \(model.processingQueue.filter { ["queued", "running", "stopping", "paused"].contains($0.state) }.count) pending") {
                    ForEach(model.processingQueue.filter { ["queued", "running", "stopping", "paused", "failed"].contains($0.state) }) { item in
                        HStack(alignment: .top) {
                            Text(item.title).lineLimit(1)
                            Text(item.stage.capitalized + (item.stage == "transcription" ? (item.engine == "mlx" ? " · MLX" : " · CPU") : " · CPU")).foregroundStyle(AlephTheme.secondary)
                            Spacer()
                            Text(item.state.capitalized).foregroundStyle(item.state == "failed" ? AlephTheme.danger : AlephTheme.secondary)
                            if ["queued", "paused"].contains(item.state) {
                                Button("Cancel") { Task { await model.cancelQueuedProcessing(item) } }
                            }
                        }.font(.caption)
                        if let error = item.error { Text(error).font(.caption).foregroundStyle(AlephTheme.danger) }
                    }
                }.font(.callout)
            }
            if let control = model.processingControl {
                if control.hasPausedWork {
                    Text(control.pausing ? "Pausing previous work at the next safe boundary. You can start a new recording now." : "Previous processing is paused. New sessions can record and transcribe normally.").font(.callout)
                    Text("Completed work is saved. An unfinished speaker inference pass restarts when resumed.").font(.caption).foregroundStyle(AlephTheme.secondary)
                    Button("Resume previous processing") { Task { await model.setProcessingPaused(false) } }.disabled(model.processingControlBusy)
                }
                if control.can_pause {
                    Button("Pause previous processing for a new session") { Task { await model.setProcessingPaused(true) } }.disabled(model.processingControlBusy)
                }
            }
            if model.selected != nil, model.segments.isEmpty {
                if model.queuedChunks > 0 {
                    Text("\(model.queuedChunks) audio chunks saved and not yet transcribed." + (model.processingControl?.current_stage == "diarization" ? " Previous speaker processing is yielding at the next model boundary." : "")).font(.caption)
                } else if model.completedChunks > 0 {
                    Text("\(model.completedChunks) chunks processed; no speech returned yet. Check the selected input if you are speaking.").font(.caption)
                } else if model.active == model.selected {
                    Text("Audio is being saved. Transcription starts only when you request it after recording.").font(.caption)
                }
            }
            if model.active != nil {
                Label("Recording audio only · transcribe when ready", systemImage: "externaldrive")
                    .font(.caption).foregroundStyle(AlephTheme.accent)
            }
            if let connectionError = model.connectionError, !model.backendStarting { Notice(text: connectionError, symbol: "network", color: .orange) }
            if let error = model.error { Notice(text: error, symbol: "exclamationmark.circle", color: .red) }
            if let warning = model.warning { Notice(text: warning, symbol: "exclamationmark.triangle", color: .orange) }
            if !model.chunkErrors.isEmpty {
                Notice(text: model.chunkErrors.joined(separator: "\n"), symbol: "waveform.badge.exclamationmark", color: .orange)
                Button("Retry failed audio chunks") { Task { await model.retry() } }
            }
            if let review = model.review, review.running {
                Button { model.showReview = true } label: {
                    Label(review.phase == "queued" ? review.message : "Review · phase \(review.phaseIndex + 1)/4 · \(review.completed)/\(review.total) completed — \(review.message)", systemImage: "arrow.triangle.2.circlepath")
                }.font(.caption)
            }
            if model.diarizationStatus == "pending" {
                Notice(text: model.selectedMeeting?.live_speakers == 1 ? "Speaker labels are being prepared for completed chunks. Transcription takes priority." : "Speaker labels are being prepared after recording and transcription finish.", symbol: "person.2.wave.2", color: AlephTheme.accent)
            }
            if let error = model.diarizationError {
                Notice(text: "Speaker labeling failed: " + error, symbol: "person.crop.circle.badge.exclamationmark", color: .orange)
                Button("Retry speaker labeling") { Task { await model.retry() } }
            }
        }
    }

    private var transcript: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("TRANSCRIPT").font(.caption2.weight(.semibold)).tracking(1).foregroundStyle(AlephTheme.secondary)
                Spacer()
                if model.segments.contains(where: { $0.original_transcript != nil }) {
                    Toggle("Original", isOn: $model.showOriginal).toggleStyle(.switch).controlSize(.mini).font(.caption)
                }
                HStack(spacing: 6) {
                    Image(systemName: "magnifyingglass").foregroundStyle(AlephTheme.secondary)
                    TextField("Find in this meeting", text: $model.filter).textFieldStyle(.plain)
                }.font(.caption).frame(width: 200).padding(8)
                    .background(AlephTheme.surface, in: RoundedRectangle(cornerRadius: 8))
            }
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 8) {
                        if model.segments.isEmpty {
                            ContentUnavailableView("Room for your next conversation", systemImage: "waveform", description: Text("Choose a meeting from the sidebar or start recording. Your transcript will appear here."))
                                .padding(.vertical, 40)
                        } else if filteredSegments.isEmpty {
                            ContentUnavailableView.search(text: model.filter)
                        }
                        ForEach(filteredSegments) { segment in
                            TranscriptCard(segment: segment, original: model.showOriginal, clock: model.timestamp(segment), labeled: model.diarizationStatus == "done" || segment.speaker != nil || segment.speaker_uncertain == 1, renameSpeaker: { if !model.backendStarting && !model.showingLiveTranscript { model.beginSpeakerRename(segment) } }) {
                                withAnimation { proxy.scrollTo(segment.id, anchor: .top) }
                            }.id(segment.id)
                        }
                    }.padding(.vertical, 4).padding(.trailing, 4)
                }
            }.frame(minHeight: 0, maxHeight: .infinity)
        }.frame(minHeight: 0, maxHeight: .infinity, alignment: .top)
    }
    private var filteredSegments: [Segment] {
        model.segments.filter { model.filter.isEmpty || (model.showOriginal ? $0.original_transcript ?? $0.transcript : $0.transcript).localizedCaseInsensitiveContains(model.filter) }
    }
}

private struct Notice: View {
    let text: String
    let symbol: String
    let color: Color
    var body: some View {
        Label(text, systemImage: symbol).font(.caption).foregroundStyle(color).textSelection(.enabled)
            .padding(10).frame(maxWidth: .infinity, alignment: .leading)
            .background(color.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
    }
}

private struct TranscriptCard: View {
    let segment: Segment
    let original: Bool
    let clock: String
    let labeled: Bool
    let renameSpeaker: () -> Void
    let jump: () -> Void
    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            if segment.speaker_uncertain == 1 {
                Image(systemName: "person.crop.circle.badge.questionmark").foregroundStyle(AlephTheme.warning).help("Speaker identity is uncertain. This passage stays visible under the speaker filter.")
            }
            if segment.recognition_uncertain == 1 {
                Image(systemName: "ear.badge.exclamationmark").foregroundStyle(AlephTheme.warning)
                    .help("Low speech-recognition confidence. Review against the retained audio.")
            }

            Button(clock, action: jump).font(.system(.caption, design: .monospaced)).buttonStyle(.plain)
                .foregroundStyle(AlephTheme.secondary).padding(.top, 4).help("Local time · elapsed \(segment.timestamp)")
            VStack(alignment: .trailing, spacing: 4) {
                HStack(spacing: 8) {
                    if segment.isEdited {
                        Label(original ? "Edited · original" : "Edited", systemImage: "pencil.circle.fill")
                            .font(.caption2.weight(.medium)).foregroundStyle(AlephTheme.accent)
                            .help(original ? "Reviewed: " + segment.transcript : "Original: " + (segment.original_transcript ?? ""))
                    }
                    if segment.speaker != nil || labeled {
                        Button(action: renameSpeaker) {
                        HStack(spacing: 6) {
                        Circle().fill(AlephTheme.color(for: segment.speaker)).frame(width: 6, height: 6)
                        Text(segment.displaySpeaker ?? "Unknown speaker").font(.caption.weight(.semibold))
                    }.foregroundStyle(AlephTheme.color(for: segment.speaker))
                        .padding(.horizontal, 7).padding(.vertical, 2)
                        .background(AlephTheme.color(for: segment.speaker).opacity(0.08), in: Capsule())
                        }.buttonStyle(.plain).disabled(segment.speaker == nil).help(segment.speaker == nil ? "No speaker was identified for this passage" : "Click to rename this speaker")
                    }
                }
                Text(original ? segment.original_transcript ?? segment.transcript : segment.transcript).font(.system(size: 15)).lineSpacing(3).textSelection(.enabled)
                    .multilineTextAlignment(.trailing).frame(maxWidth: .infinity, alignment: .trailing)
            }.frame(maxWidth: .infinity, alignment: .trailing)
        }.padding(12).background(AlephTheme.surface, in: RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(AlephTheme.border, lineWidth: 1))
            .overlay(RoundedRectangle(cornerRadius: 14).stroke(AlephTheme.text.opacity(0.04), lineWidth: 1))
    }
}
