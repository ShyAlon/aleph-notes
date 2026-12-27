import SwiftUI

struct BatchReviewPanel: View {
    @EnvironmentObject var model: MeetingViewModel
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                DialogCloseButton().frame(width: 16, height: 16)
                Label("Review All", systemImage: "text.badge.checkmark").font(.title2.bold())
                Spacer()
            }
            Text("Reviews sessions without a completed review, one at a time. Existing suggestions and accepted edits are preserved. Paused or empty sessions are skipped. Suggestions still require your approval.")
                .font(.callout).foregroundStyle(AlephTheme.secondary)
            if let batch = model.batchReview {
                if batch.state == "completed" {
                    Text(batch.total == 0 ? "No unreviewed sessions." : "Review All complete").font(.headline)
                    Text("\(batch.succeeded) reviewed · \(batch.failed) failed · \(batch.skipped) skipped")
                    if batch.failed > 0 { Text("Fix the listed failures, then choose Review All again to retry unfinished sessions.").font(.caption) }
                } else {
                    HStack {
                        if batch.state == "running" { ProgressView().controlSize(.small) }
                        Text(batch.message).font(.headline)
                        Spacer()
                        Button(batch.state == "paused" ? "Resume" : "Pause") {
                            Task { await model.setProcessingPaused(batch.state != "paused"); await model.loadBatchReview() }
                        }.disabled(model.processingControlBusy)
                    }
                    if batch.total > 0 { ProgressView(value: Double(batch.completed), total: Double(batch.total)) }
                    Text("\(batch.completed) of \(batch.total) sessions finished").font(.caption).foregroundStyle(AlephTheme.secondary)
                    if batch.state == "paused" {
                        Text("This queue is paused. Choose Resume to continue; closing or reopening it does not resume it automatically.").font(.callout).foregroundStyle(AlephTheme.warning)
                    }
                    if let current = batch.items.first(where: { $0.state == "running" }) {
                        Text(current.title).font(.subheadline.bold())
                        Text(current.review_message ?? "Waiting for the worker").font(.callout)
                        if let completed = current.completed, let total = current.total, total > 0 {
                            ProgressView(value: Double(completed), total: Double(total))
                            Text("\(current.phase?.capitalized ?? "Review") · \(completed) of \(total) sections").font(.caption)
                        }
                    }
                    Text("Closing this dialog keeps the batch running. Pause also pauses previous processing; new recordings remain available.")
                        .font(.caption).foregroundStyle(AlephTheme.secondary)
                }
                List(batch.items) { item in
                    HStack(alignment: .top) {
                        Image(systemName: symbol(item.state)).foregroundStyle(item.state == "failed" ? AlephTheme.warning : AlephTheme.accent)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(item.title).font(.headline)
                            Text(item.message ?? item.state.capitalized).font(.caption).foregroundStyle(AlephTheme.secondary)
                        }
                        Spacer()
                        if item.state == "succeeded" {
                            Button("View suggestions") { Task { await model.openBatchSession(item.meeting_id) } }
                        }
                    }.padding(.vertical, 3)
                }
            } else { ProgressView("Preparing review queue…") }
            if let warning = model.warning { Text(warning).foregroundStyle(AlephTheme.warning).font(.caption) }
            if let error = model.batchReviewError { Text(error).foregroundStyle(AlephTheme.warning).font(.caption) }
        }.padding(24).frame(width: 760, height: 620)
            .task {
                while !Task.isCancelled {
                    await model.loadBatchReview()
                    try? await Task.sleep(for: .seconds(2))
                }
            }
    }
    private func symbol(_ state: String) -> String {
        switch state {
        case "succeeded": return "checkmark.circle.fill"
        case "failed": return "exclamationmark.triangle"
        case "skipped": return "forward.end"
        case "running": return "arrow.triangle.2.circlepath"
        default: return "circle"
        }
    }
}
