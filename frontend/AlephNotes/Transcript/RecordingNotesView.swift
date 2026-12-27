import SwiftUI

private final class RecordingNotesEditor: ObservableObject {
    @Published var text: String
    @Published var saving = false

    init(text: String) { self.text = text }
    var isValid: Bool { text.unicodeScalars.count <= 20_000 }
}

struct RecordingNotesView: View {
    @EnvironmentObject private var model: MeetingViewModel
    @Environment(\.dismiss) private var dismiss
    @StateObject private var editor: RecordingNotesEditor
    private let meeting: Meeting

    init(meeting: Meeting) {
        self.meeting = meeting
        _editor = StateObject(wrappedValue: RecordingNotesEditor(text: meeting.notes ?? ""))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Recording notes").font(.title2)
            Text("Add names, terminology, or reminders. Saved notes provide context for future transcription and review and are included in exports.").foregroundStyle(AlephTheme.secondary)
            TextEditor(text: $editor.text).font(.body).frame(minHeight: 220)
            if !editor.isValid {
                Text("Notes must be 20,000 characters or fewer.").font(.caption).foregroundStyle(AlephTheme.danger)
            }
            Text("Existing results stay unchanged until you process or review again.").font(.caption).foregroundStyle(AlephTheme.secondary)
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.disabled(editor.saving)
                Button(editor.saving ? "Saving…" : "Save") {
                    editor.saving = true
                    Task {
                        defer { editor.saving = false }
                        if await model.saveNotes(meeting.id, notes: editor.text) { dismiss() }
                    }
                }.disabled(editor.saving || !editor.isValid)
            }
        }.padding(24).frame(width: 560).interactiveDismissDisabled(editor.saving)
    }
}
