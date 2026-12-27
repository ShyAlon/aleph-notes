import SwiftUI

private extension ProcessingQueueItem {
    var isCurrent: Bool { state == "running" || state == "stopping" }
    var isWaiting: Bool { state == "queued" || state == "paused" }
    var isPaused: Bool { state == "paused" || is_paused == true }
    var statusLabel: String {
        if isPaused { return "Paused" }
        if state == "done" { return "Completed" }
        if state == "cancelled" { return "Stopped" }
        return state.capitalized
    }
    var stageLabel: String { Self.label(for: stage) }
    var prerequisiteLabel: String? { prerequisite_stage.map(Self.label(for:)) }
    static func label(for stage: String) -> String {
        switch stage {
        case "transcription": return "Transcription"
        case "accurate": return "Accurate transcription"
        case "speakers": return "Speaker identification"
        case "review": return "Review"
        default: return stage.capitalized
        }
    }
    var stageIcon: String {
        switch stage {
        case "speakers": return "person.2.wave.2"
        case "review": return "text.magnifyingglass"
        default: return "waveform"
        }
    }
    var statusColor: Color {
        if isPaused || state == "stopping" { return AlephTheme.warning }
        switch state {
        case "running": return AlephTheme.accent
        case "done": return AlephTheme.success
        case "failed": return AlephTheme.danger
        default: return AlephTheme.secondary
        }
    }
}

private struct QueueStatusBadge: View {
    let item: ProcessingQueueItem

    var body: some View {
        Text(item.statusLabel)
            .font(.caption.weight(.semibold))
            .foregroundStyle(item.statusColor)
            .padding(.horizontal, 9)
            .padding(.vertical, 4)
            .background(item.statusColor.opacity(0.12), in: Capsule())
    }
}

struct ProcessingQueueView: View {
    private final class Selection: ObservableObject {
        @Published var task: ProcessingQueueItem?
    }

    @EnvironmentObject private var model: MeetingViewModel
    @StateObject private var selection = Selection()

    var body: some View {
        let tasks = model.processingQueue
        let waiting = tasks.filter(\.isWaiting)
        VStack(spacing: 0) {
            HStack(spacing: 14) {
                Button { model.showProcessingQueue = false } label: {
                    Image(systemName: "xmark.circle.fill").foregroundStyle(AlephTheme.secondary)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Close queue")
                Image(systemName: "list.bullet.rectangle")
                    .font(.title2)
                    .foregroundStyle(Color.accentColor)
                    .frame(width: 42, height: 42)
                    .background(Color.accentColor.opacity(0.12), in: RoundedRectangle(cornerRadius: 12))
                VStack(alignment: .leading, spacing: 3) {
                    Text("Task Queue").font(.title2.bold())
                    Text("\(model.meetings.filter { $0.processing?.is_active == true }.count) active · \(waiting.count) waiting")
                        .foregroundStyle(AlephTheme.secondary)
                }
                Spacer()
            }
            .padding(20)
            Divider()
            if let error = model.connectionError {
                Label("Activity updates unavailable: \(error)", systemImage: "exclamationmark.triangle")
                    .font(.caption).foregroundStyle(AlephTheme.warning).padding(.horizontal, 20).padding(.vertical, 8)
            }
            if tasks.isEmpty && !model.meetings.contains(where: { $0.processing?.is_active == true }) {
                ContentUnavailableView("No processing tasks", systemImage: "tray",
                                       description: Text("Tasks you enqueue from a meeting appear here."))
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: 20) {
                        ForEach(model.meetings.filter { $0.processing?.is_active == true }) { meeting in
                            if let activity = meeting.processing {
                                VStack(alignment: .leading, spacing: 8) {
                                    Label("Active now · \(meeting.title)", systemImage: "waveform")
                                        .font(.headline)
                                    QueueActivityView(activity: activity)
                                }
                                .padding(12)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(Color.accentColor.opacity(0.08), in: RoundedRectangle(cornerRadius: 9))
                            }
                        }
                        taskSection("Current", items: tasks.filter(\.isCurrent))
                        taskSection("Waiting", items: waiting, numbered: true)
                        taskSection("History", items: tasks.filter { !$0.isCurrent && !$0.isWaiting })
                    }
                    .padding(20)
                }
            }
        }
        .frame(maxWidth: 560, maxHeight: 490)
        .sheet(item: $selection.task) { task in
            ProcessingTaskDetailView(taskID: task.id).environmentObject(model).alephPresentation()
        }
        .task { await model.refresh() }
    }

    @ViewBuilder
    private func taskSection(_ title: String, items: [ProcessingQueueItem], numbered: Bool = false) -> some View {
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: 7) {
                Text(title.uppercased())
                    .font(.caption.weight(.semibold))
                    .tracking(1)
                    .foregroundStyle(AlephTheme.secondary)
                ForEach(Array(items.enumerated()), id: \.element.id) { index, item in
                    Button { selection.task = item } label: {
                        HStack(spacing: 12) {
                            if numbered {
                                Text("\(index + 1)").monospacedDigit().foregroundStyle(AlephTheme.secondary)
                                    .frame(minWidth: 18)
                            }
                            Image(systemName: item.stageIcon).foregroundStyle(Color.accentColor)
                            VStack(alignment: .leading, spacing: 3) {
                                Text(item.title).fontWeight(.semibold).lineLimit(1)
                                Text(item.stageLabel).font(.caption).foregroundStyle(AlephTheme.secondary)
                                if item.isCurrent,
                                   let activity = model.meetings.first(where: { $0.id == item.meeting_id })?.processing {
                                    QueueActivityView(activity: activity)
                                }
                                if item.isWaiting, let prerequisite = item.prerequisiteLabel {
                                    Text("After \(prerequisite)").font(.caption2).foregroundStyle(AlephTheme.secondary)
                                }
                            }
                            Spacer()
                            QueueStatusBadge(item: item)
                            Image(systemName: "chevron.right").font(.caption).foregroundStyle(AlephTheme.secondary)
                        }
                        .padding(12)
                        .background(AlephTheme.surface, in: RoundedRectangle(cornerRadius: 9))
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }
}

private struct ProcessingTaskDetailView: View {
    private final class ActionState: ObservableObject {
        @Published var busy = false
        @Published var confirmDelete = false
        @Published var confirmEnqueue = false
        @Published var enqueueStage = ""
        @Published var notice: String?
        @Published var error: String?
    }

    let taskID: String
    @EnvironmentObject private var model: MeetingViewModel
    @Environment(\.dismiss) private var dismiss
    @StateObject private var action = ActionState()

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 10) {
                DialogCloseButton(enabled: !action.busy).frame(width: 16, height: 16)
                Text("Task Details").font(.title2.bold())
                Spacer()
            }
            Divider()
            if let item = model.processingQueue.first(where: { $0.id == taskID }) {
                HStack {
                    Label(item.title, systemImage: item.stageIcon).font(.headline)
                    Spacer()
                    QueueStatusBadge(item: item)
                }
                if item.isCurrent,
                   let activity = model.meetings.first(where: { $0.id == item.meeting_id })?.processing {
                    QueueActivityView(activity: activity)
                }
                ScrollView {
                    Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 9) {
                        field("Stage", item.stageLabel)
                        if item.isWaiting, let prerequisite = item.prerequisiteLabel {
                            field("Runs after", prerequisite)
                        }
                        field("Engine", item.engine.map { $0.uppercased() } ?? "Unknown")
                        if let created = item.created_at {
                            field("Enqueued", TranscriptText.meetingDate(created))
                        }
                        if let rank = model.processingQueue.filter(\.isWaiting).firstIndex(where: { $0.id == taskID }) {
                            field("Queue position", "\(rank + 1)")
                        }
                        field("Meeting ID", item.meeting_id)
                        field("Task ID", item.id)
                        if let error = item.error { field("Error", error) }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(12)
                }
                .frame(height: 170)
                .background(AlephTheme.surface, in: RoundedRectangle(cornerRadius: 10))
                if let error = action.error {
                    Label(error, systemImage: "exclamationmark.circle")
                        .font(.callout)
                        .foregroundStyle(AlephTheme.danger)
                }
                if let notice = action.notice {
                    Label(notice, systemImage: "checkmark.circle")
                        .font(.callout).foregroundStyle(AlephTheme.secondary)
                }
                taskActions(item)
            } else {
                Text("This task is no longer in the queue.").foregroundStyle(AlephTheme.secondary)
            }
        }
        .padding(20)
        .frame(width: 520)
        .interactiveDismissDisabled(action.busy)
    }

    private func field(_ label: String, _ value: String) -> some View {
        GridRow(alignment: .top) {
            Text(label).foregroundStyle(AlephTheme.secondary)
            Text(value).textSelection(.enabled)
        }
    }

    private func taskActions(_ item: ProcessingQueueItem) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Button { perform(item, item.isPaused ? "resume" : "pause") } label: {
                    Label(item.isPaused ? "Resume" : "Pause", systemImage: item.isPaused ? "play" : "pause")
                }
                .disabled(!item.isWaiting && item.state != "running")
                Button { perform(item, "stop") } label: {
                    Label("Stop", systemImage: "stop")
                }
                .disabled(!item.isWaiting && item.state != "running")
                Button(role: .destructive) { action.confirmDelete = true } label: {
                    Label("Delete…", systemImage: "trash")
                }
                .disabled(item.isCurrent)
            }
            .frame(maxWidth: .infinity, alignment: .trailing)
            HStack {
                Button { perform(item, "top") } label: {
                    Label("Move to Top", systemImage: "arrow.up.to.line")
                }
                Button { perform(item, "bottom") } label: {
                    Label("Move to Bottom", systemImage: "arrow.down.to.line")
                }
            }
            .disabled(!item.isWaiting)
            .frame(maxWidth: .infinity, alignment: .trailing)
            Menu("Add to Queue") {
                enqueueOption("Transcribe", stage: "transcription")
                enqueueOption("Identify Speakers", stage: "speakers")
                enqueueOption("Review", stage: "review")
                Divider()
                enqueueOption("Full Cycle…", stage: "cycle")
            }
            .disabled(model.active != nil || model.backendStarting)
            .frame(maxWidth: .infinity, alignment: .trailing)
        }
        .disabled(action.busy)
        .confirmationDialog("Delete this task?", isPresented: $action.confirmDelete, titleVisibility: .visible) {
            Button("Delete Task", role: .destructive) { perform(item, "delete") }
        } message: {
            Text("The meeting, its recording, and any saved results are kept.")
        }
        .alert(action.enqueueStage == "cycle" ? "Enqueue full cycle?" : "Enqueue \(ProcessingQueueItem.label(for: action.enqueueStage).lowercased())?",
               isPresented: $action.confirmEnqueue) {
            Button("Cancel", role: .cancel) {}
            Button("Add to Queue") { enqueue(item) }
        } message: {
            Text(action.enqueueStage == "cycle"
                 ? "Transcription, speaker identification, and review will run in that order."
                 : "The new task will use this meeting’s recording and context.")
        }
    }

    private func enqueueOption(_ title: String, stage: String) -> some View {
        Button(title) {
            action.enqueueStage = stage
            action.confirmEnqueue = true
        }
    }

    private func enqueue(_ item: ProcessingQueueItem) {
        let stage = action.enqueueStage
        action.busy = true
        action.notice = nil
        action.error = nil
        Task {
            defer { action.busy = false }
            do {
                try await model.enqueueProcessing(meetingID: item.meeting_id, stage: stage)
                action.notice = stage == "cycle" ? "Full cycle added to the queue." : "Task added to the queue."
            } catch {
                action.error = error.localizedDescription
            }
        }
    }

    private func perform(_ item: ProcessingQueueItem, _ operation: String) {
        action.busy = true
        action.error = nil
        Task {
            defer { action.busy = false }
            do {
                try await model.manageProcessingTask(item, action: operation)
                if operation == "delete" { dismiss() }
            } catch {
                action.error = error.localizedDescription
            }
        }
    }
}

private struct QueueActivityView: View {
    let activity: SessionProcessing

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(activity.activity_label ?? activity.label).font(.callout.weight(.medium))
            Text(activity.detail).font(.caption).foregroundStyle(AlephTheme.secondary)
            if let phase = activity.phase_text { Text(phase).font(.caption) }
            if let counter = activity.progress_text {
                Text(counter).font(.caption.monospacedDigit())
            } else if let pending = activity.progress_pending {
                Text(pending).font(.caption).foregroundStyle(AlephTheme.secondary)
            }
            if let step = activity.step_text { Text(step).font(.caption).foregroundStyle(AlephTheme.secondary) }
            if activity.shows_progress {
                if let progress = activity.progress {
                    ProgressView(value: progress)
                } else {
                    ProgressView().progressViewStyle(.linear)
                }
            } else if activity.is_active == true {
                ProgressView().controlSize(.small)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
