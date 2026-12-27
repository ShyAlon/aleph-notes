import Foundation

@MainActor func runSpeakerFilterChecks() throws {
    var meeting=Meeting(id:"m",title:"Filter",start_time:"2026-10-29T08:00:00Z",end_time:"ended",diarization_status:"done",diarization_error:nil)
    meeting.only_speaker="Speaker #1"
    let kept=Segment(id:1,meeting_id:"m",start_sec:0,end_sec:1,transcript:"KEEP",speaker:"Speaker #1")
    let excluded=Segment(id:2,meeting_id:"m",start_sec:1,end_sec:2,transcript:"EXCLUDE",speaker:"Speaker #2")
    let unknown=Segment(id:3,meeting_id:"m",start_sec:2,end_sec:3,transcript:"UNKNOWN",speaker:nil)
    var ambiguous=Segment(id:4,meeting_id:"m",start_sec:3,end_sec:4,transcript:"AMBIGUOUS",speaker:"Speaker #2")
    ambiguous.speaker_uncertain=1
    let rows=[kept,excluded,unknown,ambiguous]
    let text=TranscriptText.render(meeting:meeting,segments:rows)
    try check(text.contains("KEEP") && text.contains("UNKNOWN") && text.contains("AMBIGUOUS"),"Unknown speech stays visible")
    try check(!text.contains("EXCLUDE") && text.contains("Speaker filter: Speaker #1"),"Export defensively excludes other speakers")
    try check(text.contains("Speaker uncertain"),"Exports preserve uncertainty")
    meeting.only_speaker=nil
    try check(TranscriptText.render(meeting:meeting,segments:rows).contains("EXCLUDE"),"Clearing filter restores all text")
    print("Speaker filter checks passed: exports, unknown speech, uncertainty, and reversible selection.")
}
