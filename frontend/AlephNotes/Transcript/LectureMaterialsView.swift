import SwiftUI

private final class ContextTermsEditor: ObservableObject {
    @Published var editingTerms = false
    @Published var termsText = ""
    @Published var savingTerms = false
}

struct LectureMaterialsView: View {
    @EnvironmentObject var model: MeetingViewModel
    @StateObject private var editor = ContextTermsEditor()
    var body: some View {
        GroupBox {
            VStack(alignment:.leading,spacing:8) {
                HStack {
                    Label("Lecture materials",systemImage:"doc.text.magnifyingglass").font(.caption.bold())
                    Spacer()
                    Button(model.importingMaterials ? "Importing…" : "Add PDF/PPTX…") { Task { await model.addMaterials() } }.disabled(model.importingMaterials || model.backendStarting)
                }
                Text(model.materialDropTargeted ? "Release to import lecture materials" : "Drop PDF or PPTX files here. Hebrew and English are read together locally, without an LLM; ready context guides the next chunk.")
                    .font(.caption).foregroundStyle(model.materialDropTargeted ? AlephTheme.accent : AlephTheme.secondary)
                if let context=model.lectureContext {
                    ForEach(context.documents) { item in
                        VStack(alignment:.leading,spacing:3) {
                            HStack {
                                Text(item.filename).lineLimit(1)
                                Spacer()
                                Text(item.progressLabel).monospacedDigit().foregroundStyle(AlephTheme.secondary)
                                if item.state == "ready" { Button("Read again") { Task { await model.reextractMaterial(item) } } }
                                if item.state == "failed" { Button("Retry") { Task { await model.retryMaterial(item) } } }
                                Button { Task { await model.removeMaterial(item) } } label: { Image(systemName:"xmark.circle") }.buttonStyle(.plain).help("Remove this context source")
                            }.font(.caption)
                            if item.state == "extracting" && item.total>0 { ProgressView(value:Double(item.completed),total:Double(item.total)) }
                            if let message=item.error ?? item.warning { Text(message).font(.caption2).foregroundStyle(AlephTheme.warning) }
                        }
                    }
                    Divider()
                    HStack {
                        Text("Context terms · \(context.terms.count)").font(.caption.bold())
                        Spacer()
                        if !editor.editingTerms {
                            Button("Edit terms…") {
                                editor.termsText = context.terms.joined(separator: "\n")
                                editor.editingTerms = true
                            }.disabled(model.backendStarting)
                        }
                    }
                    if editor.editingTerms {
                        Text("One term per line. Add terms or delete unwanted terms. Up to 80 terms, 100 characters each.").font(.caption).foregroundStyle(AlephTheme.secondary)
                        TextEditor(text: $editor.termsText).font(.body).frame(height: 140)
                        HStack {
                            Spacer()
                            Button("Cancel") { editor.editingTerms = false }.disabled(editor.savingTerms)
                            Button(editor.savingTerms ? "Saving…" : "Save terms") {
                                editor.savingTerms = true
                                Task {
                                    if await model.saveContextTerms(editor.termsText) { editor.editingTerms = false }
                                    editor.savingTerms = false
                                }
                            }.disabled(editor.savingTerms || model.backendStarting)
                        }
                    } else {
                        Text(context.terms.isEmpty ? "No context terms. Add your own with Edit terms." : context.terms.joined(separator: ", "))
                            .font(.caption).textSelection(.enabled)
                    }
                }
            }
        }.background(model.materialDropTargeted ? AlephTheme.accent.opacity(0.08) : Color.clear)
    }
}
