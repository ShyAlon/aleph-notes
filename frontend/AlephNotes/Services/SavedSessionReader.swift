import Foundation

/// Read-only access while a previous backend is shutting down. Never changes the database.
struct SavedSessionReader {
    let database: String
    let pythonPath: String?
    init(pythonPath: String? = nil) {
        let root = ProcessInfo.processInfo.environment["ALEPH_DATA_DIR"] ?? "~/Library/Application Support/AlephNotes"
        database = (root as NSString).expandingTildeInPath + "/notes.sqlite3"
        self.pythonPath = pythonPath ?? (Bundle.main.object(forInfoDictionaryKey:"AlephWorkspacePath") as? String).map { $0 + "/.venv/bin/python" }
    }
    private func read<T: Decodable>(_ sql: String) async throws -> T {
        let path = database
        guard let pythonPath, FileManager.default.isExecutableFile(atPath:pythonPath) else {
            throw Failure.message("The configured local Python runtime is missing; reopen the packaged app from its checkout.")
        }
        return try await Task.detached {
            let process = Process(), output = Pipe(), errors = Pipe()
            process.executableURL = URL(fileURLWithPath: pythonPath)
            // Use the backend's SQLite build. The system sqlite3 CLI can fail to
            // open a read-only WAL database after its sidecars are checkpointed.
            process.arguments = ["-c", """
import json, sqlite3, sys
from pathlib import Path
with sqlite3.connect(Path(sys.argv[1]).as_uri() + '?mode=ro', uri=True, timeout=1) as db:
    db.row_factory = sqlite3.Row
    print(json.dumps([dict(row) for row in db.execute(sys.argv[2])], ensure_ascii=False))
""", path, sql]
            process.standardOutput = output; process.standardError = errors
            try process.run()
            let data = output.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            guard process.terminationStatus == 0 else { throw Failure.message("Cannot read saved sessions while the backend is stopping.") }
            return try JSONDecoder().decode(T.self, from: data.isEmpty ? Data("[]".utf8) : data)
        }.value
    }
    func meetings() async throws -> [Meeting] {
        try await read("SELECT * FROM meetings ORDER BY sort_order,start_time DESC,id;")
    }
    func segments(_ id: String) async throws -> [Segment] {
        let quoted = id.replacingOccurrences(of: "'", with: "''")
        return try await read("SELECT s.*,n.name AS speaker_name FROM segments s LEFT JOIN speaker_names n ON n.meeting_id=s.meeting_id AND n.speaker=s.speaker WHERE s.meeting_id='\(quoted)' ORDER BY s.start_sec,s.id;")
    }
}
