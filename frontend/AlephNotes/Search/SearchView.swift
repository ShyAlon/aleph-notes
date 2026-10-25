import SwiftUI
struct SearchView: View {
    @EnvironmentObject var model: MeetingViewModel
    var body: some View {
        VStack(alignment: .leading) {
            TextField("Search all meetings", text: $model.query).textFieldStyle(.roundedBorder)
                .task(id: model.query) {
                    try? await Task.sleep(for: .milliseconds(250))
                    if !Task.isCancelled { await model.search() }
                }
            if !model.query.isEmpty {
                ScrollView {
                    ForEach(model.matches) { result in
                        Button {
                            model.selected = result.meeting_id
                        } label: {
                            VStack(alignment: .leading) {
                                Text(model.timestamp(result)).font(.caption)
                                if let speaker = result.displaySpeaker { Text(speaker).font(.caption.bold()).foregroundStyle(.tint) }
                                Text(result.transcript).lineLimit(3)
                            }.frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 5)
                        }.buttonStyle(.plain)
                    }
                }.frame(maxHeight: 180)
            }
        }
    }
}
