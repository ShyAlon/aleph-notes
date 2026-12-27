import SwiftUI
private final class SettingsNavigation: ObservableObject {
    @Published var openAIKey: String?
    @Published var deepSeekKey: String?
    @Published var installedModels: [String] = []
    @Published var modelListError: String?
    @Published var testing = false
    @Published var loadingModels = false
    @Published var testMessage: String?
    @Published var testFailed = false
}

struct SettingsView: View {
    @EnvironmentObject var model: MeetingViewModel
    @StateObject private var navigation = SettingsNavigation()
    private func setting<Value>(_ key: WritableKeyPath<AppSettings, Value>, _ name: String) -> Binding<Value> {
        Binding(get: { model.settings[keyPath: key] }, set: { value in
            model.settings[keyPath: key] = value
            Diagnostics.action("settings_changed", fields: ["setting": name])
        })
    }
    private func audioFilter<Value>(_ key: WritableKeyPath<AudioFilterSettings, Value>, _ name: String) -> Binding<Value> {
        Binding(get: { (model.settings.audio_filters ?? AudioFilterSettings())[keyPath: key] }, set: { value in
            var filters = model.settings.audio_filters ?? AudioFilterSettings()
            filters[keyPath: key] = value
            model.settings.audio_filters = filters
            Diagnostics.action("settings_changed", fields: ["setting": "audio_filters." + name])
        })
    }
    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                DialogCloseButton().frame(width: 16, height: 16)
                Image(systemName: "gearshape.fill").font(.title2).foregroundStyle(AlephTheme.accent)
                    .frame(width: 44, height: 44).background(AlephTheme.accent.opacity(0.1), in: RoundedRectangle(cornerRadius: 12))
                VStack(alignment: .leading, spacing: 3) {
                    Text("Settings").font(.title2.bold())
                    Text("Recording, recognition, review and storage").font(.callout).foregroundStyle(AlephTheme.secondary)
                }
                Spacer()
            }.padding(.horizontal, 24).padding(.vertical, 20)
            HStack(spacing: 6) {
                ForEach(SettingsTab.allCases) { tab in
                    Button { model.settingsTab = tab } label: {
                        VStack(spacing: 6) {
                            Image(systemName: tab.icon).font(.system(size: 18))
                            Text(tab.rawValue).font(.callout.weight(.medium))
                        }
                        .frame(maxWidth: .infinity).padding(.vertical, 10)
                        .foregroundStyle(model.settingsTab == tab ? AlephTheme.accent : AlephTheme.secondary)
                        .background(model.settingsTab == tab ? AlephTheme.accent.opacity(0.1) : Color.clear, in: RoundedRectangle(cornerRadius: 10))
                        .contentShape(RoundedRectangle(cornerRadius: 10))
                    }.buttonStyle(.plain)
                        .accessibilityLabel(tab.rawValue + " settings")
                        .accessibilityValue(model.settingsTab == tab ? "Selected" : "")
                }
            }.padding(.horizontal, 24).padding(.bottom, 12)
            Divider()
            tabContent.frame(maxWidth: .infinity, maxHeight: .infinity)
            Divider()
            VStack(alignment: .leading, spacing: 8) {
                if let error = model.error {
                    Label(error, systemImage: "exclamationmark.circle").font(.caption).foregroundStyle(AlephTheme.danger).textSelection(.enabled)
                }
                HStack(spacing: 12) {
                    Text(model.active != nil ? "Stop recording to save settings." : "Language saves immediately. Save applies other changes.")
                        .font(.caption).foregroundStyle(AlephTheme.secondary).fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 8)
                    Button("Done") { model.showSettings = false }
                    Button("Save settings") {
                        Task { await model.saveSettings(openAIKey: navigation.openAIKey, deepSeekKey: navigation.deepSeekKey) }
                    }
                        .keyboardShortcut(.defaultAction)
                        .disabled(model.active != nil || model.languageBusy || model.backendStarting || navigation.testing)
                }
            }.padding(.horizontal, 24).padding(.vertical, 16)
        }
        .frame(width: 720, height: 680)
        .alephAppearance()
        .task { await model.loadSettings() }
    }

    @ViewBuilder private var tabContent: some View {
        switch model.settingsTab {
        case .recording:
                settingsPage {
                    settingsCard("Audio capture") {
                        Picker("Audio input", selection: setting(\.input_device, "input_device")) {
                            Text("System default").tag(nil as Int?)
                            ForEach(model.devices) { device in Text(device.name).tag(Optional(device.id)) }
                        }
                        Stepper("Chunk: \(model.settings.chunk_seconds) seconds", value: setting(\.chunk_seconds, "chunk_seconds"), in: 5...120)
                        Text("Two-minute chunks are the default. Transcription starts only when you add it to the processing queue; stopping early saves the partial chunk. The accurate pass keeps two seconds of neighboring audio on each side.").font(.caption).foregroundStyle(AlephTheme.secondary)
                        Text("To capture meeting audio, select BlackHole and configure a Multi-Output Device in Audio MIDI Setup. A single input is recorded; mix microphone and system audio upstream if needed.").font(.caption).foregroundStyle(AlephTheme.secondary)
                    }
                }
        case .transcription:
                settingsPage {
                    settingsCard("Language") {
                        LanguagePicker()
                        Text("Saved immediately. Changes apply to the next chunk that starts transcription; a chunk already processing keeps its language. Auto-detect identifies the language separately for each chunk.").font(.caption).foregroundStyle(AlephTheme.secondary)
                    }
                    settingsCard("Speech recognition") {
                        Picker("Transcription engine", selection: Binding(get: { model.settings.transcription_engine ?? "cpu" }, set: {
                            model.settings.transcription_engine = $0
                            Diagnostics.action("settings_changed", fields: ["setting": "transcription_engine"])
                        })) {
                            Text("CPU · Faster Whisper").tag("cpu")
                            Text("Apple GPU · MLX (experimental)").tag("mlx")
                        }
                        Text("Save before adding a request to the queue. Each request keeps its selected engine, including when transcribing an existing recording again. GPU mode uses separately cached weights and can require more memory. Refinement and independent audio checks use CPU.").font(.caption).foregroundStyle(AlephTheme.secondary)
                        if model.settings.transcription_engine == "mlx" {
                            Text("One-time setup: .venv/bin/python scripts/setup-mlx.py --model hebrew_large. Use hebrew for Hebrew Turbo, or multilingual for English and Auto. Inference never downloads weights.")
                                .font(.caption).foregroundStyle(AlephTheme.secondary).textSelection(.enabled)
                        }
                        Picker("Speech recognition", selection: Binding(get: { model.settings.transcription_model ?? "hebrew_large" }, set: {
                            model.settings.transcription_model = $0
                            Diagnostics.action("settings_changed", fields: ["setting": "transcription_model"])
                        })) {
                            Text("Hebrew Turbo (faster)").tag("hebrew")
                            Text("Hebrew Large-v3 (slower, more memory)").tag("hebrew_large")
                            Text("Multilingual Whisper").tag("multilingual")
                        }
                        Text("Model selection applies to new recordings and uses cached weights only. English and Auto use multilingual Whisper. Hebrew mode is intended for mostly Hebrew speech; compare recordings with English terminology before choosing a preference.").font(.caption).foregroundStyle(AlephTheme.secondary)
                        Text("Refinement runs only when you choose Refine transcript from the meeting’s actions. Recordings retain audio for context edits and later reruns.").font(.caption).foregroundStyle(AlephTheme.secondary)
                        Toggle("Group fragments and hide isolated words",isOn:Binding(get:{model.settings.clean_fragments ?? true},set:{model.settings.clean_fragments=$0}))
                        Text("New recordings group connected fragments before storage and review. Isolated single words are kept as recoverable source text. Use Show isolated words to inspect them.").font(.caption).foregroundStyle(AlephTheme.secondary)
                    }
                    settingsCard("Audio filters · optional") {
                        Toggle("Remove low rumble (below 80 Hz)", isOn: audioFilter(\.rumble, "rumble"))
                        Picker("Electrical hum removal", selection: audioFilter(\.hum_hz, "hum_hz")) {
                            Text("Off").tag(0)
                            Text("50 Hz").tag(50)
                            Text("60 Hz").tag(60)
                        }
                        Toggle("Reduce steady background noise (gentle)", isOn: audioFilter(\.denoise, "denoise"))
                        Toggle("Normalize voice level", isOn: audioFilter(\.normalize, "normalize"))
                        Text("Save to apply to subsequent transcription, refinement and audio rechecks, including existing sessions. Already saved text is unchanged until you rerun processing. Original recordings, playback and audio exports remain unchanged. Filters can reduce recognition accuracy; compare with them off.")
                            .font(.caption).foregroundStyle(AlephTheme.secondary)
                        Text("Processing time, CPU time and sampled memory are recorded in diagnostic logs. See Settings → Diagnostics to open the logs folder.")
                            .font(.caption).foregroundStyle(AlephTheme.secondary)
                    }
                    settingsCard("Recognition hints") {
                        TextField("Topic (e.g. inorganic chemistry)", text: Binding(get: { model.settings.transcription_topic ?? "" }, set: {
                            model.settings.transcription_topic = String($0.prefix(160))
                            Diagnostics.action("settings_changed", fields: ["setting": "transcription_topic"])
                        }))
                        TextField("Vocabulary: Hebrew terms, English equivalents, names", text: Binding(get: { model.settings.transcription_vocabulary ?? "" }, set: {
                            model.settings.transcription_vocabulary = String($0.prefix(1200))
                            Diagnostics.action("settings_changed", fields: ["setting": "transcription_vocabulary"])
                        }), axis: .vertical).lineLimit(3...5)
                        Text("Save before recording. Keep hints short and specific; new sessions keep their own hints for recognition and later audio rechecks. They do not change saved transcripts. Clear them when changing subjects.").font(.caption).foregroundStyle(AlephTheme.secondary)
                    }
                }
        case .review:
            settingsPage { reviewSettings }
        case .speakers:
                settingsPage {
                    settingsCard("Speaker identification") {
                        Text("Speaker identification runs only when requested from a meeting’s actions, after transcription. Voice labels can be regenerated from retained audio.").font(.caption).foregroundStyle(AlephTheme.secondary)
                        if model.settings.speaker_model_available != true {
                            Text("Speaker model not installed. Recording will continue without labels until setup is complete. See docs/speakers.md.").font(.caption).foregroundStyle(AlephTheme.secondary).foregroundStyle(AlephTheme.warning)
                        }
                    }
                }
        case .storage:
                settingsPage {
                    settingsCard("Audio library") {
                        if let storage = model.storage {
                            LabeledContent("Free disk space", value: ByteCountFormatter.string(fromByteCount: storage.free_bytes, countStyle: .file))
                            Text("Recording stops automatically below " + ByteCountFormatter.string(fromByteCount: storage.reserve_bytes, countStyle: .file) + " free space.").font(.caption).foregroundStyle(AlephTheme.secondary)
                        }
                        Text("Recordings retain lossless audio so you can edit context and transcribe again. Audio is removed only through the cleanup actions below; low-disk protection stays active.").font(.caption).foregroundStyle(AlephTheme.secondary)
                        if let library = model.audioLibrary {
                            LabeledContent("Retained audio", value: ByteCountFormatter.string(fromByteCount: library.total_bytes, countStyle: .file))
                            Button("Clean up retained audio…") { model.requestAudioCleanup() }
                                .disabled(library.reclaimable_bytes == 0)
                            ForEach(library.meetings.filter { $0.bytes > 0 }) { item in
                                HStack {
                                    Text(item.title).lineLimit(1)
                                    Spacer()
                                    Text(ByteCountFormatter.string(fromByteCount: item.bytes, countStyle: .file)).font(.caption).foregroundStyle(AlephTheme.secondary)
                                    Button("Delete audio…") { model.requestAudioCleanup(meetingID: item.meeting_id) }.disabled(!item.can_clean)
                    }
                }
            }
                    }
                    settingsCard("Database location") {
                        LabeledContent("Database", value: model.settings.database_location ?? "Loading…")
                        Text("Set ALEPH_DATA_DIR before launching both processes to change storage location.").font(.caption).foregroundStyle(AlephTheme.secondary)
                    }
                }
        case .diagnostics:
                settingsPage {
                    settingsCard("Backend and logs") {
                        Text(BuildInfo.label).font(.caption).foregroundStyle(AlephTheme.secondary)
                        UpdateProgressView()
                        Text("Updates include the app and backend. Saved work is preserved, and any required restart happens automatically.").font(.caption).foregroundStyle(AlephTheme.secondary)
                        HStack {
                            Button("Debug Console…") { model.openDebugConsole() }
                            UpdateAppButton()
                        }
                        Text(model.updateAvailable ? "A newer version is ready to install." : "Your app is up to date.").font(.caption).foregroundStyle(AlephTheme.secondary)
                        Text(Diagnostics.folder.path).font(.caption).foregroundStyle(AlephTheme.secondary).textSelection(.enabled)
                        Button("Open Logs Folder") {
                            Diagnostics.action("open_logs")
                            do {
                                try FileManager.default.createDirectory(at: Diagnostics.folder, withIntermediateDirectories: true)
                                NSWorkspace.shared.open(Diagnostics.folder)
                            } catch { Diagnostics.failed("open logs folder", error); model.error = error.localizedDescription }
                        }
                        Text("App actions, warnings, errors and processing events share app.log: 16 files of up to 2 MB each. Use Debug Console to inspect them.").font(.caption).foregroundStyle(AlephTheme.secondary)
                    }
                    settingsCard("Transcription comparison") {
                        Text("Compare the current recognizer, wider decoding, and a Hebrew-specialized model on the same retained audio. Results do not replace meeting transcripts. Stop the backend before running scripts/compare-transcription.sh; see docs/transcription-comparison.md.").font(.caption).foregroundStyle(AlephTheme.secondary).textSelection(.enabled)
                        if let workspace = Bundle.main.object(forInfoDictionaryKey: "AlephWorkspacePath") as? String {
                            Button("Open Transcription Comparisons") {
                                Diagnostics.action("open_transcription_comparisons")
                                let folder = URL(fileURLWithPath: workspace).appendingPathComponent("comparisons")
                                do {
                                    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
                                    NSWorkspace.shared.open(folder)
                                } catch { Diagnostics.failed("open transcription comparisons", error); model.error = error.localizedDescription }
                            }
                        }
                    }
                }
        }
    }

    private var reviewProvider: String { model.settings.review_provider ?? "ollama" }

    private var reviewSettings: some View {
        settingsCard("Review provider") {
            Group {
                Picker("Provider", selection: Binding(get: { reviewProvider }, set: {
                    model.settings.review_provider = $0
                    navigation.testMessage = nil
                })) {
                    Text("Ollama (local)").tag("ollama")
                    Text("OpenAI").tag("openai")
                    Text("DeepSeek").tag("deepseek")
                }
                switch reviewProvider {
                case "openai":
                    cloudFields("OpenAI", modelField: \.openai_model, defaultModel: "gpt-4.1-mini",
                                key: $navigation.openAIKey, saved: model.settings.openai_key_saved == true)
                case "deepseek":
                    cloudFields("DeepSeek", modelField: \.deepseek_model, defaultModel: "deepseek-flash",
                                key: $navigation.deepSeekKey, saved: model.settings.deepseek_key_saved == true)
                default:
                    HStack {
                        TextField("Model ID", text: reviewModel(\.review_model, fallback: "gemma3:4b"))
                        if !navigation.installedModels.isEmpty {
                            Menu("Installed models") {
                                ForEach(navigation.installedModels, id: \.self) { name in
                                    Button(name) { reviewModel(\.review_model, fallback: "gemma3:4b").wrappedValue = name }
                                }
                            }.fixedSize()
                        }
                        Button("Refresh models") { Task { await refreshReviewModels() } }
                            .disabled(navigation.loadingModels || model.backendStarting)
                    }
                    if let error = navigation.modelListError {
                        Text(error).font(.caption).foregroundStyle(AlephTheme.secondary)
                    }
                    Text("Ollama processes review text on this Mac. Install a model in Ollama, then refresh the list or enter its model ID.")
                        .font(.caption).foregroundStyle(AlephTheme.secondary)
                }
            }
            .disabled(navigation.testing)
            HStack(spacing: 10) {
                Button("Test connection") { Task { await testReviewConnection() } }
                    .disabled(navigation.testing || model.backendStarting)
                if navigation.testing { ProgressView().controlSize(.small) }
                Text("Sends one Hello world prompt using these settings.").font(.caption).foregroundStyle(AlephTheme.secondary)
            }
            if let message = navigation.testMessage {
                Label(message, systemImage: navigation.testFailed ? "exclamationmark.circle" : "checkmark.circle")
                    .font(.callout).foregroundStyle(navigation.testFailed ? AlephTheme.danger : Color.green)
                    .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            }
        }
        .task(id: reviewProvider) {
            if reviewProvider == "ollama" { await refreshReviewModels() }
        }
    }

    private func reviewModel(_ field: WritableKeyPath<AppSettings, String?>, fallback: String) -> Binding<String> {
        Binding(get: { model.settings[keyPath: field] ?? fallback }, set: {
            model.settings[keyPath: field] = $0
            navigation.testMessage = nil
        })
    }

    private func cloudFields(_ name: String, modelField: WritableKeyPath<AppSettings, String?>,
                             defaultModel: String, key: Binding<String?>, saved: Bool) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            TextField("Model ID", text: reviewModel(modelField, fallback: defaultModel))
            HStack {
                SecureField(saved && key.wrappedValue == nil ? "API key saved. Enter a replacement" : "API key",
                            text: Binding(get: { key.wrappedValue ?? "" }, set: {
                    key.wrappedValue = $0.isEmpty ? nil : $0
                    navigation.testMessage = nil
                }))
                if saved && key.wrappedValue != "" {
                    Button("Remove key", role: .destructive) {
                        key.wrappedValue = ""
                        navigation.testMessage = nil
                    }
                } else if key.wrappedValue == "" {
                    Button("Keep saved key") {
                        key.wrappedValue = nil
                        navigation.testMessage = nil
                    }
                }
            }
            Text("Reviews send transcript excerpts and relevant context to \(name) and may incur API charges. Save settings to apply this provider.")
                .font(.caption).foregroundStyle(AlephTheme.secondary)
        }
    }

    private func refreshReviewModels() async {
        guard !navigation.loadingModels else { return }
        navigation.loadingModels = true
        defer { navigation.loadingModels = false }
        do {
            navigation.installedModels = try await model.installedReviewModels()
            navigation.modelListError = nil
        } catch {
            navigation.modelListError = error.localizedDescription
        }
    }

    private func testReviewConnection() async {
        guard !navigation.testing else { return }
        navigation.testing = true
        navigation.testMessage = nil
        defer { navigation.testing = false }
        do {
            navigation.testMessage = try await model.testReview(openAIKey: navigation.openAIKey, deepSeekKey: navigation.deepSeekKey)
            navigation.testFailed = false
        } catch {
            navigation.testMessage = error.localizedDescription
            navigation.testFailed = true
        }
    }

    private func settingsPage<Content: View>(@ViewBuilder content: () -> Content) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18, content: content)
                .frame(maxWidth: .infinity, alignment: .leading).padding(20)
        }
    }

    private func settingsCard<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(title).font(.headline)
            VStack(alignment: .leading, spacing: 12, content: content)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(18).frame(maxWidth: .infinity, alignment: .leading)
        .background(AlephTheme.surface, in: RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(AlephTheme.border, lineWidth: 1))
    }
}
