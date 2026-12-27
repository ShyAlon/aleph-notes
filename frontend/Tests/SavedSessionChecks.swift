import Foundation

@main struct SavedSessionChecks {
    static func main() async throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        setenv("ALEPH_DATA_DIR", folder.path, 1)
        let db = folder.appendingPathComponent("notes.sqlite3").path
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/sqlite3")
        process.arguments = [db, "CREATE TABLE meetings(id,title,start_time,end_time,diarization_status,diarization_error,sort_order); INSERT INTO meetings VALUES('m','Saved','2026-10-28',NULL,'pending',NULL,0); CREATE TABLE segments(id,meeting_id,chunk_number,start_sec,end_sec,transcript,speaker,original_transcript); INSERT INTO segments VALUES(1,'m',0,0,10,'Saved passage','Speaker #1',NULL); CREATE TABLE speaker_names(meeting_id,speaker,name); INSERT INTO speaker_names VALUES('m','Speaker #1','Alias');"]
        try process.run(); process.waitUntilExit()
        precondition(process.terminationStatus == 0)
        let before = try Data(contentsOf: URL(fileURLWithPath: db))
        let reader = SavedSessionReader(pythonPath: FileManager.default.currentDirectoryPath + "/.venv/bin/python")
        let meetings = try await reader.meetings()
        let segments = try await reader.segments("m")
        let injected = try await reader.segments("m' OR 1=1 --")
        precondition(meetings.count == 1 && segments.first?.speaker_name == "Alias" && injected.isEmpty)
        let after = try Data(contentsOf: URL(fileURLWithPath: db))
        precondition(after == before)
        // Read committed rows still in WAL, without ignoring the live journal.
        let writer=Process(), ready=Pipe(), release=Pipe()
        writer.executableURL=URL(fileURLWithPath:FileManager.default.currentDirectoryPath + "/.venv/bin/python")
        writer.arguments=["-c", """
import sqlite3,sys
with sqlite3.connect(sys.argv[1]) as db:
    db.execute('PRAGMA journal_mode=WAL')
    db.execute("INSERT INTO meetings VALUES('wal','In WAL','2026-10-29',NULL,'pending',NULL,1)")
    db.commit()
    print('ready',flush=True)
    sys.stdin.readline()
""", db]
        writer.standardOutput=ready;writer.standardInput=release
        try writer.run()
        defer { try? release.fileHandleForWriting.close();writer.waitUntilExit() }
        _ = ready.fileHandleForReading.availableData
        let beforeWALRead=try Data(contentsOf:URL(fileURLWithPath:db))
        let withWAL=try await reader.meetings()
        precondition(withWAL.count==2 && withWAL.contains { $0.id=="wal" })
        let afterWALRead=try Data(contentsOf:URL(fileURLWithPath:db))
        precondition(beforeWALRead==afterWALRead)
        print("Saved session checks passed: sidebar loading, transcript aliases, SQL quoting, and no database changes.")
    }
}
