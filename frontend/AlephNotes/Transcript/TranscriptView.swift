import SwiftUI

enum AlephTheme {
    static let accent = Color(red: 0.12, green: 0.48, blue: 0.43)
    static let speakers: [Color] = [accent, .indigo, .orange, .pink, .blue, .purple]
    static func color(for speaker: String?) -> Color {
        let number = Int((speaker ?? "").split(separator: "#").last ?? "") ?? 1
        return speakers[max(0, number - 1) % speakers.count]
    }
}

struct TranscriptView: View {
    @EnvironmentObject var model: MeetingViewModel
    @Environment(\.colorScheme) private var colorScheme
    private var validRename: Bool {
        let title = model.renameTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        return !model.busy && !title.isEmpty && title.unicodeScalars.count <= 200
    }
    var body: some View {
        NavigationSplitView {
            sidebar
        } detail: {
            VStack(alignment: .leading, spacing: 20) {
                header
                notices
                transcript
                HStack(spacing: 6) {
                    Image(systemName: "lock.shield")
                    Text("On your Mac · Hebrew & English")
                    Spacer()
                    if let feedback = model.feedback { Label(feedback, systemImage: "checkmark.circle.fill").foregroundStyle(AlephTheme.accent) }
                }.font(.caption).foregroundStyle(Color.secondary)
            }.padding(28)
                .background(LinearGradient(colors: [Color(nsColor: .windowBackgroundColor), AlephTheme.accent.opacity(0.04)], startPoint: .top, endPoint: .bottomTrailing))
        }
        .tint(AlephTheme.accent)
        .sheet(isPresented: $model.showReview, onDismiss: { model.presentPendingAudioCleanup() }) { ReviewPanel().environmentObject(model) }
        .sheet(isPresented: $model.showSettings, onDismiss: { model.presentPendingAudioCleanup() }) {
            VStack(alignment: .trailing, spacing: 0) {
                SettingsView().environmentObject(model)
                Button("Done") { model.showSettings = false }.keyboardShortcut(.cancelAction).padding()
            }
        }
        .sheet(item: $model.renamingSpeaker) { target in
            VStack(alignment: .leading, spacing: 16) {
                Label("Rename speaker", systemImage: "person.crop.circle.badge.checkmark").font(.headline)
                Text("Update every passage for this speaker in this meeting.").font(.callout).foregroundStyle(Color.secondary)
                TextField("Speaker name", text: $model.speakerName).textFieldStyle(.roundedBorder)
                    .onSubmit { if model.validSpeakerName { Task { await model.saveSpeakerName() } } }
                if let error = model.speakerRenameError { Text(error).foregroundStyle(.red).font(.caption) }
                HStack {
                    Button("Use \(target.speaker)") { model.speakerName = target.speaker }.disabled(model.speakerRenameBusy)
                    Spacer()
                    Button("Cancel") { model.renamingSpeaker = nil }.keyboardShortcut(.cancelAction).disabled(model.speakerRenameBusy)
                    Button("Save") { Task { await model.saveSpeakerName() } }.keyboardShortcut(.defaultAction).disabled(!model.validSpeakerName)
                }
            }.padding(24).frame(width: 440).interactiveDismissDisabled(model.speakerRenameBusy)
        }
        .sheet(item: $model.renamingMeeting) { _ in
            VStack(alignment: .leading, spacing: 16) {
                Label("Rename meeting", systemImage: "pencil").font(.headline)
                TextField("Meeting title", text: $model.renameTitle).textFieldStyle(.roundedBorder)
                    .onSubmit { if validRename { Task { await model.renameMeeting() } } }
                if let error = model.error { Text(error).foregroundStyle(.red).textSelection(.enabled) }
                HStack {
                    Spacer()
                    Button("Cancel") { model.renamingMeeting = nil }.keyboardShortcut(.cancelAction).disabled(model.busy)
                    Button("Save") { Task { await model.renameMeeting() } }
                        .keyboardShortcut(.defaultAction).disabled(!validRename)
                }
            }.padding(24).frame(width: 400).interactiveDismissDisabled(model.busy)
        }
        .alert("Delete meeting?", isPresented: $model.confirmingDeletion, presenting: model.deletingMeeting) { meeting in
            Button("Delete", role: .destructive) { Task { await model.deleteMeeting(meeting) } }
            Button("Cancel", role: .cancel) { model.deletingMeeting = nil }
        } message: { meeting in
            Text("Delete “\(meeting.title)” and its transcript and retained audio? This cannot be undone.")
        }
        .alert("Delete retained audio?", isPresented: $model.confirmingAudioCleanup) {
            Button("Delete audio", role: .destructive) { Task { await model.cleanAudio() } }
            Button("Cancel", role: .cancel) { }
        } message: {
            Text("This permanently removes eligible retained recordings. Transcripts and review decisions stay intact. Audio needed by recording, processing or review is excluded.")
        }
        .onChange(of: model.selected) { _, _ in
            model.editingTitle = false
            model.review = nil
            model.showOriginal = false
            model.feedback = nil
            model.segments = []
            Task { await model.loadTranscript() }
        }
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 10) {
                Image(systemName: "waveform").font(.title2).foregroundStyle(.white)
                    .frame(width: 40, height: 40).background(AlephTheme.accent, in: RoundedRectangle(cornerRadius: 12))
                VStack(alignment: .leading, spacing: 3) {
                    Text("Aleph Notes").font(.system(.headline, design: .rounded))
                    Text("YOUR MEETING LIBRARY").font(.system(size: 9, weight: .semibold)).tracking(1).foregroundStyle(Color.secondary)
                }
                Spacer()
            }.padding(20)
            HStack {
                Text("MEETINGS").font(.caption2.weight(.semibold)).tracking(1)
                Spacer()
                Text("\(model.meetings.count)").monospacedDigit()
            }.foregroundStyle(Color.secondary).padding(.horizontal, 20).padding(.bottom, 6)
            List(model.meetings, selection: $model.selected) { meeting in
                HStack(spacing: 10) {
                    Image(systemName: model.active == meeting.id ? "record.circle.fill" : "text.alignright")
                        .foregroundStyle(model.active == meeting.id ? .red : AlephTheme.accent)
                    VStack(alignment: .leading, spacing: 5) {
                        Text(meeting.title).font(.system(.body, design: .rounded).weight(.medium)).foregroundStyle(colorScheme == .dark ? Color(white: 0.94) : Color(white: 0.12)).lineLimit(1)
                        Text(TranscriptText.meetingDate(meeting.start_time)).font(.caption2).foregroundStyle(colorScheme == .dark ? Color(white: 0.65) : Color(white: 0.4)).lineLimit(1)
                    }
                    Spacer(minLength: 0)
                    Menu {
                        meetingActions(meeting)
                    } label: { Image(systemName: "ellipsis").frame(width: 18, height: 24) }
                    .menuStyle(.borderlessButton).fixedSize().help("Meeting actions")
                }.padding(.vertical, 8).tag(meeting.id)
                    .contextMenu { meetingActions(meeting) }
                    .onTapGesture(count: 2) { model.beginRename(meeting) }
            }.listStyle(.sidebar)
            Divider().padding(.horizontal)
            SearchView().padding(16)
            HStack {
                Image(systemName: "externaldrive.badge.checkmark")
                Text("Local workspace")
                Spacer()
                Button { model.showSettings = true } label: { Image(systemName: "gearshape") }.buttonStyle(.plain).help("Settings")
            }.font(.caption).foregroundStyle(Color.secondary).padding(18)
        }.foregroundStyle(Color.primary).navigationSplitViewColumnWidth(min: 260, ideal: 290, max: 360)
    }

    @ViewBuilder private func meetingActions(_ meeting: Meeting) -> some View {
        Button("Rename…", systemImage: "pencil") { model.beginRename(meeting) }.disabled(model.busy)
        Button("Delete…", systemImage: "trash", role: .destructive) { model.requestDelete(meeting) }
            .disabled(model.busy || model.active == meeting.id)
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Label(model.active == nil ? "PRIVATE TRANSCRIPTS" : "RECORDING", systemImage: model.active == nil ? "lock.fill" : "record.circle.fill")
                    .font(.caption2.weight(.bold)).tracking(1).foregroundStyle(model.active == nil ? AlephTheme.accent : .red)
                Spacer()
                Button { Task { await model.toggleRecording() } } label: {
                    Label(model.active == nil ? "Record meeting" : "Stop recording", systemImage: model.active == nil ? "plus" : "stop.fill")
                }.buttonStyle(.borderedProminent).controlSize(.large).disabled(model.busy)
            }
            if let meeting = model.selectedMeeting {
                if model.editingTitle {
                    HStack {
                        TitleTextField(text: $model.inlineTitle, enabled: !model.busy,
                            onCommit: { Task { await model.saveInlineTitle() } },
                            onCancel: { if !model.busy { model.editingTitle = false } })
                            .frame(height: 42)
                        Button { Task { await model.saveInlineTitle() } } label: { Image(systemName: "checkmark") }.disabled(!model.validInlineTitle)
                        Button { model.editingTitle = false } label: { Image(systemName: "xmark") }.disabled(model.busy)
                    }
                } else {
                    Button { model.editTitle() } label: {
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            Text(meeting.title).font(.system(size: 30, weight: .semibold, design: .rounded)).lineLimit(2)
                            Image(systemName: "pencil").font(.body).foregroundStyle(Color.secondary)
                        }.foregroundStyle(Color.primary)
                    }.buttonStyle(.plain).disabled(model.busy).help("Click to edit meeting title")
                }
                HStack {
                    Label(TranscriptText.meetingDate(meeting.start_time), systemImage: "calendar")
                    Text("·")
                    Text("\(model.segments.count) passages")
                    Spacer()
                    Button { model.showReview = true } label: { Label("Review", systemImage: "text.magnifyingglass") }
                        .disabled(!model.canShareTranscript || model.active != nil)
                    Button { model.copyTranscript() } label: { Label("Copy", systemImage: "doc.on.doc") }
                        .disabled(!model.canShareTranscript).help("Copy the entire transcript")
                    Button { Task { await model.exportTranscript() } } label: {
                        Label(model.exporting ? "Exporting…" : "Export ZIP", systemImage: "square.and.arrow.up")
                    }.disabled(!model.canShareTranscript || model.exporting)
                }.font(.caption).foregroundStyle(Color.secondary)
            } else {
                Text("A little more clarity.").font(.system(size: 30, weight: .semibold, design: .rounded))
                Text("Record a meeting. Keep every word on your Mac.").foregroundStyle(Color.secondary)
            }
            HStack(spacing: 8) {
                Image(systemName: "pencil.line").foregroundStyle(Color.secondary)
                TextField("Optional title for your next recording", text: $model.title).textFieldStyle(.plain)
            }.font(.callout).padding(11).background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 10))
        }
    }

    private var notices: some View {
        VStack(alignment: .leading, spacing: 8) {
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
                Notice(text: "Speaker labels are being prepared after recording and transcription finish.", symbol: "person.2.wave.2", color: AlephTheme.accent)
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
                Text("TRANSCRIPT").font(.caption2.weight(.semibold)).tracking(1).foregroundStyle(Color.secondary)
                Spacer()
                if model.segments.contains(where: { $0.original_transcript != nil }) {
                    Toggle("Original", isOn: $model.showOriginal).toggleStyle(.switch).controlSize(.mini).font(.caption)
                }
                HStack(spacing: 6) {
                    Image(systemName: "magnifyingglass").foregroundStyle(Color.secondary)
                    TextField("Find in this meeting", text: $model.filter).textFieldStyle(.plain)
                }.font(.caption).frame(width: 200).padding(8)
                    .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 8))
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
                            TranscriptCard(segment: segment, original: model.showOriginal, clock: model.timestamp(segment), labeled: model.diarizationStatus == "done", renameSpeaker: { model.beginSpeakerRename(segment) }) {
                                withAnimation { proxy.scrollTo(segment.id, anchor: .top) }
                            }.id(segment.id)
                        }
                    }.padding(.vertical, 4).padding(.trailing, 4)
                }
            }
        }.frame(maxHeight: .infinity)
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
            Button(clock, action: jump).font(.system(.caption, design: .monospaced)).buttonStyle(.plain)
                .foregroundStyle(Color.secondary).padding(.top, 4).help("Local time · elapsed \(segment.timestamp)")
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
        }.padding(12).background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.primary.opacity(0.04), lineWidth: 1))
    }
}
