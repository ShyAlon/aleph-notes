import Foundation

/// Keep UTC storage intact; render dates with the Mac's local time zone.
enum TranscriptText {
    static func date(_ value: String) -> Date? {
        let parser = ISO8601DateFormatter()
        parser.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let result = parser.date(from: value) { return result }
        parser.formatOptions = [.withInternetDateTime]
        return parser.date(from: value)
    }
    static func clock(start: String, offset: Double, timeZone: TimeZone = .autoupdatingCurrent) -> String {
        guard let date = date(start) else { return "—" }
        let formatter = DateFormatter()
        formatter.locale = .autoupdatingCurrent
        formatter.timeZone = timeZone
        formatter.dateFormat = "HH:mm:ss"
        return formatter.string(from: date.addingTimeInterval(offset))
    }
    static func meetingDate(_ start: String, timeZone: TimeZone = .autoupdatingCurrent) -> String {
        guard let date = date(start) else { return "Unknown date" }
        let formatter = DateFormatter()
        formatter.locale = .autoupdatingCurrent
        formatter.timeZone = timeZone
        formatter.dateStyle = .medium
        formatter.timeStyle = .short
        return formatter.string(from: date)
    }
    static func render(meeting: Meeting, segments: [Segment], timeZone: TimeZone = .autoupdatingCurrent, original: Bool = false, includeFragments: Bool = false, version: String? = nil) -> String {
        let segments = segments.filter { $0.isVisible(for: meeting.only_speaker,includeFragments:includeFragments) }
        var lines = [meeting.title, meetingDate(meeting.start_time, timeZone: timeZone), "Time zone: \(timeZone.identifier)", ""]
        if let notes = meeting.notes, !notes.isEmpty { lines += ["Recording notes", notes, "", "Transcript", ""] }
        if let only = meeting.only_speaker {
            lines += ["Speaker filter: " + (segments.first(where: { $0.speaker == only })?.displaySpeaker ?? only), "Unidentified or uncertain speech is included. Other identified speakers are hidden.", ""]
        }
        if let version { lines += ["Transcription: " + version, ""] }
        if meeting.end_time == nil || meeting.diarization_status == "pending" || meeting.accurate_status == "pending" {
            lines += ["Snapshot — recording or processing may still be in progress.", ""]
        }
        if segments.contains(where: { $0.original_transcript != nil }) { lines += [original ? "Version: Original transcript" : "Version: Reviewed transcript (accepted changes only)", "Edited passages: \(segments.filter { $0.isEdited }.count)", ""] }
        for segment in segments.sorted(by: { ($0.start_sec, $0.id) < ($1.start_sec, $1.id) }) {
            let speaker = segment.displaySpeaker.map { " · " + $0 } ?? ""
            let identity = segment.speaker_uncertain == 1 ? " · Speaker uncertain" : ""
            let confidence = segment.recognition_uncertain == 1 ? " · Needs listening" : ""
            let edited = segment.isEdited ? (original ? " · Edited; original shown" : " · Edited") : ""
            lines.append("[\(clock(start: meeting.start_time, offset: segment.start_sec, timeZone: timeZone))\(speaker)\(edited)\(confidence)\(identity)] \(original ? segment.original_transcript ?? segment.transcript : segment.transcript)")
            if segment.isEdited && !original, let before = segment.original_transcript {
                lines.append("  Original: " + before)
            }
        }
        return lines.joined(separator: "\n") + "\n"
    }
}
