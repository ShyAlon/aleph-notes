import SwiftUI

struct ReviewPanel: View {
    @EnvironmentObject var model: MeetingViewModel
    private let phases = ["Context & entities", "Correction scan", "Audio recheck", "Prepare comparison"]
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                DialogCloseButton().frame(width: 16, height: 16)
                Label("Manual transcript review", systemImage: "text.badge.checkmark").font(.headline)
                Spacer()
            }
            if let job = model.review {
                HStack(spacing: 12) {
                    ForEach(Array(phases.enumerated()), id: \.offset) { index, label in
                        Label(label, systemImage: job.state == "ready" || (job.state == "running" && index < job.phaseIndex) ? "checkmark.circle.fill" : "circle")
                            .font(.caption2).foregroundStyle(index == job.phaseIndex && job.running ? AlephTheme.accent : AlephTheme.secondary)
                    }
                }
                if let warning = model.warning { Text(warning).font(.caption).foregroundStyle(AlephTheme.warning) }
                if job.running {
                    HStack {
                        ProgressView().controlSize(.small)
                        Text(job.phase == "queued" ? "Queued" : "Phase \(job.phaseIndex + 1) of 4 · \(phases[job.phaseIndex])").font(.subheadline.bold())
                        Spacer()
                        Button("Cancel review") { Task { await model.cancelReview() } }.disabled(job.cancel_requested != 0)
                    }
                    if job.total > 0 {
                        ProgressView(value: Double(job.completed), total: Double(job.total))
                        Text("\(job.completed) of \(job.total) sections completed in this phase").font(.caption).foregroundStyle(AlephTheme.secondary)
                    }
                    Text(job.message).font(.callout)
                    Text("Each completed section is saved. Interrupted reviews resume automatically when the app restarts.").font(.caption).foregroundStyle(AlephTheme.secondary)
                } else {
                    Text(job.message).font(.callout.bold())
                    if let error = job.error { Text(error).foregroundStyle(AlephTheme.warning) }
                    if job.state == "ready" {
                        Text(job.audio_available == 0 ? "Text-only review · no retained audio available" : "Retained audio available for uncertain-passage rechecks")
                            .font(.caption).foregroundStyle(AlephTheme.secondary)
                        if let domains = job.analysis.domains, !domains.isEmpty {
                            Text("Provisional context: " + domains.joined(separator: " · ")).font(.callout)
                        }
                        if let entities = job.analysis.entities, !entities.isEmpty {
                            Text("Candidate entities/terms: " + entities.map(\.value).joined(separator: ", ")).font(.caption).textSelection(.enabled).lineLimit(4)
                        }
                        if let vocabulary = job.analysis.vocabulary, !vocabulary.isEmpty {
                            Text("Provisional vocabulary: " + vocabulary.joined(separator: ", ")).font(.caption).lineLimit(3).textSelection(.enabled)
                        }
                        HStack {
                            Button("Accept All Suggestions") { Task { await model.acceptAllSuggestions() } }
                                .buttonStyle(.borderedProminent).disabled(model.reviewBusy || job.acceptAllCount == 0)
                            Text("\(job.acceptAllCount) pending wording changes").font(.caption).foregroundStyle(AlephTheme.secondary)
                        }
                        Text("Audio-unresolved passages, blocked numeric changes and unchanged uncertainty flags stay for individual review. You can undo each acceptance.").font(.caption).foregroundStyle(AlephTheme.secondary)
                        ScrollView {
                            LazyVStack(alignment: .leading, spacing: 12) {
                                ForEach(job.proposals) { proposal in
                                    VStack(alignment: .leading, spacing: 8) {
                                        HStack {
                                            Text(model.selectedMeeting.map { TranscriptText.clock(start: $0.start_time, offset: proposal.start_sec) } ?? "—").monospacedDigit()
                                            if let name = model.segments.first(where: { $0.id == proposal.segment_id })?.displaySpeaker { Text(name) }
                                            if proposal.uncertain != 0 { Label((proposal.audio_unresolved ?? 0) != 0 ? "Needs listening" : "Needs checking", systemImage: "questionmark.circle").foregroundStyle(AlephTheme.warning) }
                                            Spacer()
                                            Text(proposal.decision.capitalized).foregroundStyle(AlephTheme.secondary)
                                        }.font(.caption)
                                        if job.audio_available != 0 {
                                            HStack {
                                                Button("Listen (up to 45s)") { Task { await model.listen(proposal.start_sec, end: model.segments.first(where: { $0.id == proposal.segment_id })?.end_sec ?? proposal.start_sec+15) } }
                                                Button("Stop audio") { model.stopAudio() }
                                            }.font(.caption)
                                        }
                                        Text("Original").font(.caption.bold())
                                        Text(proposal.original).textSelection(.enabled)
                                        Text("Suggested").font(.caption.bold()).foregroundStyle(AlephTheme.accent)
                                        Text(proposal.proposed).textSelection(.enabled)
                                        Text(proposal.reason).font(.caption).foregroundStyle(AlephTheme.secondary).textSelection(.enabled)
                                        if proposal.blocked != 0 { Text("A number, formula, charge, or unit changed. This suggestion is blocked.").font(.caption).foregroundStyle(AlephTheme.danger) }
                                        if let audio = proposal.audio_evidence {
                                            Text("Audio recheck (another hypothesis): " + audio).font(.caption).textSelection(.enabled)
                                        }
                                        HStack {
                                            if proposal.decision == "pending" {
                                                Button("Accept") { Task { await model.decide(proposal, decision: "accepted") } }.disabled(proposal.blocked != 0 || model.reviewBusy)
                                                Button("Reject") { Task { await model.decide(proposal, decision: "rejected") } }.disabled(model.reviewBusy)
                                            } else {
                                                Button(proposal.decision == "accepted" ? "Undo acceptance" : "Reconsider") { Task { await model.decide(proposal, decision: "pending") } }.disabled(model.reviewBusy)
                                            }
                                        }
                                    }.padding(12).frame(maxWidth: .infinity, alignment: .leading)
                                        .background(AlephTheme.surface, in: RoundedRectangle(cornerRadius: 10))
                                }
                            }
                        }
                    }
                    if job.state != "ready" || !job.proposals.contains(where: { $0.decision == "pending" }) {
                        Button(["failed", "blocked", "cancelled", "paused"].contains(job.state) ? "Resume review" : "Run review again") { Task { await model.startReview() } }.disabled(model.reviewBusy || model.active != nil)
                    }
                }
            } else {
                Text("The review model selected in Settings scans short sections for context and proposes wording corrections. Uncertain passages are rechecked against audio when retained. Your original transcript stays available.")
                Button("Start review") { Task { await model.startReview() } }.disabled(model.reviewBusy || model.active != nil || model.segments.isEmpty)
            }
            if let error = model.error { Text(error).font(.caption).foregroundStyle(AlephTheme.danger).textSelection(.enabled) }
        }.padding(24).frame(width: 720, height: 620)
    }
}
