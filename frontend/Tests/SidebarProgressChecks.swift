import Foundation

@MainActor func runSidebarProgressChecks() throws {
    let full=Data(#"{"state":"review","label":"Reviewing","detail":"Checking wording","progress":0.5,"shows_progress":true,"is_active":true,"completed":3,"total":6,"progress_text":"3 out of 6 sections completed","phase_text":"Phase 2 out of 4","activity_label":"Reviewing"}"#.utf8)
    let decoded=try JSONDecoder().decode(SessionProcessing.self,from:full)
    try check(decoded.is_active == true && decoded.progress_text == "3 out of 6 sections completed", "Sidebar must decode active status and visible counters")
    try check(decoded.phase_text == "Phase 2 out of 4" && decoded.progress == 0.5,"Phase and progress must stay consistent")
    let legacy=Data(#"{"state":"transcription","label":"Transcribing","detail":"Older backend","progress":0.2,"shows_progress":true}"#.utf8)
    let old=try JSONDecoder().decode(SessionProcessing.self,from:legacy)
    try check(old.is_active == nil && old.progress_text == nil,"An older running backend must remain readable")
    print("Sidebar progress checks passed: active phase counters and older-backend compatibility.")
}
