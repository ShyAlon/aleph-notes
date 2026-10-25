import SwiftUI
struct SettingsView: View {
    @EnvironmentObject var model: MeetingViewModel
    var body: some View {
        ScrollView { Form {
            Picker("Audio input", selection: $model.settings.input_device) {
                Text("System default").tag(nil as Int?)
                ForEach(model.devices) { device in Text(device.name).tag(Optional(device.id)) }
            }
            Stepper("Chunk: \(model.settings.chunk_seconds) seconds", value: $model.settings.chunk_seconds, in: 5...60)
            Text("To capture meeting audio, select BlackHole and configure a Multi-Output Device in Audio MIDI Setup. A single input is recorded; mix microphone and system audio upstream if needed.").font(.caption)
            Toggle("Label speakers (Speaker #1, #2, …)", isOn: $model.settings.speaker_labels)
                .disabled(model.active != nil)
            Text("Labels are assigned after recording stops. Audio is stored as lossless FLAC and removed after labeling succeeds; this adds processing time and memory use.").font(.caption)
            if model.settings.speaker_model_available != true {
                Text("Speaker model not installed. Recording will continue without labels until setup is complete. See docs/speakers.md.").font(.caption).foregroundStyle(.orange)
            }
            if let storage = model.storage {
                LabeledContent("Free disk space", value: ByteCountFormatter.string(fromByteCount: storage.free_bytes, countStyle: .file))
                Text("Recording stops automatically below " + ByteCountFormatter.string(fromByteCount: storage.reserve_bytes, countStyle: .file) + " free space.").font(.caption)
            }
            Toggle("Retain audio for debugging", isOn: $model.settings.retain_audio_for_debug).disabled(model.active != nil)
            Text("New recordings keep compressed FLAC after processing for manual review and audio rechecks. This is independent of verbose logs. Low-disk protection remains active.").font(.caption)
            if let library = model.audioLibrary {
                LabeledContent("Retained audio", value: ByteCountFormatter.string(fromByteCount: library.total_bytes, countStyle: .file))
                Button("Clean up retained audio…") { model.requestAudioCleanup() }
                    .disabled(library.reclaimable_bytes == 0)
                ForEach(library.meetings.filter { $0.bytes > 0 }) { item in
                    HStack {
                        Text(item.title).lineLimit(1)
                        Spacer()
                        Text(ByteCountFormatter.string(fromByteCount: item.bytes, countStyle: .file)).font(.caption)
                        Button("Delete audio…") { model.requestAudioCleanup(meetingID: item.meeting_id) }.disabled(!item.can_clean)
                    }
                }
            }
            LabeledContent("Review model", value: model.settings.review_model ?? "Local Ollama")
            Text("Run scripts/setup-review.sh once before manual review.").font(.caption)
            LabeledContent("Database", value: model.settings.database_location ?? "Loading…")
            Text("Set ALEPH_DATA_DIR before launching both processes to change storage location.").font(.caption)
            Button("Save") { Task { await model.saveSettings() } }.disabled(model.active != nil)
            Divider()
            Text("Diagnostics").font(.headline)
            Text(Diagnostics.folder.path).font(.caption).textSelection(.enabled)
            Button("Open Logs Folder") {
                do {
                    try FileManager.default.createDirectory(at: Diagnostics.folder, withIntermediateDirectories: true)
                    NSWorkspace.shared.open(Diagnostics.folder)
                } catch { Diagnostics.failed("open logs folder", error); model.error = error.localizedDescription }
            }
            Text("Backend: rotating backend.log files and Terminal. App: Console → local.aleph.notes. Use ALEPH_LOG_LEVEL=DEBUG for backend request timings.").font(.caption)
            if let error = model.error { Text(error).foregroundStyle(.red) }
        }.padding(24) }.frame(width: 560, height: 660).task { await model.loadSettings() }
    }
}
