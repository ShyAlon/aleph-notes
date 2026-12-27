import Foundation

enum CheckFailure: Error { case failed(String) }
func check(_ condition: @autoclosure () -> Bool, _ message: String) throws {
    if !condition() { throw CheckFailure.failed(message) }
}
func run(_ path: String, _ arguments: [String]) throws -> Data {
    let process = Process()
    let output = Pipe()
    process.executableURL = URL(fileURLWithPath: path)
    process.arguments = arguments
    process.standardOutput = output
    try process.run()
    let data = output.fileHandleForReading.readDataToEndOfFile()
    process.waitUntilExit()
    try check(process.terminationStatus == 0, "Process failed: " + path)
    return data
}

@main struct TranscriptChecks {
    @MainActor static func main() throws {
        try runTitleEditorBindingChecks()
        try runSpeakerFilterChecks()
        try runSidebarProgressChecks()
        let zone = TimeZone(identifier: "Asia/Jerusalem")!
        try check(TranscriptText.clock(start: "2026-07-01T12:00:00+00:00", offset: 30, timeZone: zone) == "15:00:30", "Summer local time")
        try check(TranscriptText.clock(start: "2026-01-01T12:00:00.000000Z", offset: 0, timeZone: zone) == "14:00:00", "Winter/fractional date parsing")
        try check(TranscriptText.clock(start: "2026-07-01T20:59:50Z", offset: 20, timeZone: zone) == "00:00:10", "Crossing local midnight")
        try check(TranscriptText.clock(start: "2026-10-24T22:59:50Z", offset: 20, timeZone: zone) == "01:00:10", "Clock changes during daylight saving transition")
        try check(TranscriptText.clock(start: "invalid", offset: 0, timeZone: zone) == "—", "Invalid timestamps must not invent a date")
        let meeting = Meeting(id: "meeting", title: "פגישת צוות", start_time: "2026-07-01T12:00:00Z", end_time: "2026-07-01T12:01:00Z", diarization_status: "done", diarization_error: nil)
        var annotated = meeting
        annotated.notes = "Miriam: nucleation\nCdSe"
        try check(TranscriptText.render(meeting: annotated, segments: []).contains("Recording notes\nMiriam: nucleation\nCdSe"), "Notes included verbatim in export")
        let second = Segment(id: 2, meeting_id: "meeting", start_sec: 30, end_sec: 40, transcript: "שלום עולם", speaker: "Speaker #2")
        let first = Segment(id: 1, meeting_id: "meeting", start_sec: 0, end_sec: 10, transcript: "Hello", speaker: "Speaker #1")
        let text = TranscriptText.render(meeting: meeting, segments: [second, first], timeZone: zone)
        try check(text.contains("[15:00:00 · Speaker #1] Hello"), "Local clock/speaker export")
        try check(text.contains("[15:00:30 · Speaker #2] שלום עולם"), "Hebrew export")
        try check(text.range(of: "Hello")!.lowerBound < text.range(of: "שלום עולם")!.lowerBound, "Chronological ordering")
        try check(text.contains("Asia/Jerusalem"), "Export time zone")
        var corrected = second
        corrected.original_transcript = "הידים"
        let reviewedText = TranscriptText.render(meeting: meeting, segments: [corrected], timeZone: zone)
        let originalText = TranscriptText.render(meeting: meeting, segments: [corrected], timeZone: zone, original: true)
        try check(reviewedText.contains("שלום עולם") && reviewedText.contains("accepted changes only"), "Reviewed copy/export version")
        try check(originalText.contains("הידים") && !originalText.contains("שלום עולם"), "Original copy/export version")
        try check(!first.isEdited && corrected.isEdited, "Edited flag reflects actual changes")
        try check(reviewedText.contains(" · Edited]") && reviewedText.contains("  Original: הידים"), "Edited export includes original wording")
        try check(reviewedText.contains("Edited passages: 1"), "Edited passage count")
        try check(originalText.contains("Edited; original shown"), "Original export retains edit provenance")
        var reverted = second
        reverted.original_transcript = second.transcript
        try check(!reverted.isEdited, "Undo removes the edited marker when wording matches the original")
        let revertedText = TranscriptText.render(meeting: meeting, segments: [reverted], timeZone: zone)
        try check(!revertedText.contains(" · Edited]") && !revertedText.contains("  Original:"), "Undone changes must not be exported as edits")
        var named = corrected
        named.speaker_name = "דנה"
        let namedText = TranscriptText.render(meeting: meeting, segments: [named], timeZone: zone)
        try check(named.displaySpeaker == "דנה" && named.speaker == "Speaker #2", "Display name preserves speaker identity")
        try check(namedText.contains(" · דנה · Edited]") && !namedText.contains("Speaker #2"), "Renamed speaker appears in copied/exported text")
        var isolated = Segment(id:9,meeting_id:"meeting",start_sec:0,end_sec:1,transcript:"isolatedword",speaker:nil)
        isolated.suppressed_fragment = 1
        try check(!TranscriptText.render(meeting:meeting,segments:[isolated]).contains("isolatedword"), "Isolated fragments hidden in export")
        try check(TranscriptText.render(meeting:meeting,segments:[isolated],includeFragments:true).contains("isolatedword"), "Explicit fragment export retains source")
        let contextJSON = Data(#"{"documents":[{"id":"doc","filename":"lecture.pdf","state":"extracting","completed":3,"total":165,"error":null,"warning":null}],"terms":["CdSe","תרמודינמי"],"fingerprint":"source"}"#.utf8)
        let context = try JSONDecoder().decode(LectureContext.self,from:contextJSON)
        try check(context.documents[0].progressLabel == "Extracting 3 out of 165 pages" && context.terms.count == 2, "Lecture context API and page progress")
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let zip = folder.appendingPathComponent("Meeting עברית with spaces.zip")
        try TranscriptArchive.write(text: namedText, to: zip)
        let unpacked = try run("/usr/bin/unzip", ["-p", zip.path, "transcript.txt"])
        try check(String(data: unpacked, encoding: .utf8) == namedText, "ZIP UTF-8 text roundtrip")
        let names = String(data: try run("/usr/bin/unzip", ["-Z1", zip.path]), encoding: .utf8)!
        try check(names.split(separator: "\n").map(String.init) == ["transcript.txt"], "ZIP must contain only the text transcript")
        print("Frontend transcript checks passed: local clocks, DST, Unicode, ordering, ZIP roundtrip and contents.")
    }
}
