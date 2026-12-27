import SwiftUI

struct SessionActionGrid: View {
    @EnvironmentObject private var model: MeetingViewModel
    let meeting: Meeting
    let openNotes: () -> Void

    var body: some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 180), spacing: 12)], alignment: .leading, spacing: 12) {
            Button("Notes", systemImage: "note.text", action: openNotes)
                .disabled(model.backendStarting)
                .help("Open notes and transcription context for this recording")
            Button("Review", systemImage: "text.magnifyingglass") { model.showReview = true }
                .disabled(!model.canShareTranscript || model.active != nil || model.showingLiveTranscript || model.processingQueue.contains {
                    $0.meeting_id == meeting.id && ["queued", "running", "stopping"].contains($0.state)
                })
                .help("Review this transcript and suggested corrections")
            Button(model.showFragments ? "Hide isolated words" : "Show isolated words",
                   systemImage: model.showFragments ? "checkmark.square.fill" : "square") {
                model.showFragments.toggle()
                Task { await model.loadTranscript() }
            }
            .buttonStyle(SessionActionButtonStyle(selected: model.showFragments))
            .accessibilityValue(model.showFragments ? "Shown" : "Hidden")
            .help("Show or hide isolated word fragments in this transcript")
            Button("Copy transcript", systemImage: "doc.on.doc") { model.copyTranscript() }
                .disabled(!model.canShareTranscript)
                .help("Copy the entire transcript")
            Button(model.exporting ? "Exporting…" : "Export transcript ZIP", systemImage: "square.and.arrow.up") {
                Task { await model.exportTranscript() }
            }
            .disabled(!model.canShareTranscript || model.exporting)
            .help("Save the complete transcript as a ZIP archive")
            Button("Open Audio Folder", systemImage: "folder") { Task { await model.openAudioFolder(meeting) } }
                .help("Open this session’s audio folder in Finder and select its saved audio files")
            Button(model.exportingAudio ? "Exporting Audio…" : "Export Audio…", systemImage: "waveform") {
                Task { await model.exportAudio(meeting) }
            }
            .disabled(model.exportingAudio || model.backendStarting || model.active == meeting.id)
            .help(model.active == meeting.id ? "Stop recording before exporting session audio" : "Save all session audio as one lossless compressed FLAC file")
            if ["pending", "failed", "done"].contains(meeting.accurate_status ?? "") {
                Button(model.showingLiveTranscript ? "Show accurate transcript" : "Compare live transcript", systemImage: "arrow.left.arrow.right") {
                    Task { await model.toggleLiveTranscript() }
                }
                .disabled(model.backendStarting)
                .help("Switch between the original live transcript and the accurate transcript")
            }
        }
        .buttonStyle(SessionActionButtonStyle())
    }
}

private struct SessionActionButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var isEnabled
    var selected = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 14, weight: .semibold))
            .labelStyle(.titleAndIcon)
            .lineLimit(2)
            .fixedSize(horizontal: false, vertical: true)
            .multilineTextAlignment(.leading)
            .padding(.horizontal, 14).padding(.vertical, 12)
            .frame(maxWidth: .infinity, minHeight: 58, alignment: .leading)
            .foregroundStyle(AlephTheme.text)
            .background(AlephTheme.surface, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12)
                .fill(AlephTheme.accent.opacity(configuration.isPressed ? 0.22 : selected ? 0.12 : 0)))
            .overlay(RoundedRectangle(cornerRadius: 12)
                .strokeBorder(selected ? AlephTheme.accent : AlephTheme.border, lineWidth: selected ? 1.5 : 1))
            .contentShape(RoundedRectangle(cornerRadius: 12))
            .opacity(isEnabled ? 1 : 0.45)
    }
}
