import Foundation

struct ApiClient: Sendable {
    let socket: SocketClient
    init() {
        let directory = ProcessInfo.processInfo.environment["ALEPH_DATA_DIR"] ?? "~/Library/Application Support/AlephNotes"
        socket = SocketClient(path: (directory as NSString).expandingTildeInPath + "/backend.sock")
    }
    private func send(_ method: String, _ path: String, body: Data? = nil, timeout: Int = 5, reportConnectionFailures: Bool = true) async throws -> Data {
        do { return try await socket.request(method, path, body: body, timeoutSeconds: timeout) }
        catch {
            let connectionFailure: Bool
            if let failure=error as? Failure, case .connection=failure { connectionFailure=true }
            else { connectionFailure=false }
            if reportConnectionFailures || !connectionFailure { Diagnostics.failed(method + " " + path, error) }
            throw error
        }
    }
    private func encode<T: Encodable>(_ value: T) throws -> Data {
        do { return try JSONEncoder().encode(value) }
        catch { Diagnostics.failed("encode API request", error); throw error }
    }
    func get<T: Decodable>(_ path: String, timeoutSeconds: Int = 5, reportConnectionFailures: Bool = true) async throws -> T {
        let data = try await send("GET", path, timeout: timeoutSeconds, reportConnectionFailures: reportConnectionFailures)
        do { return try JSONDecoder().decode(T.self, from: data) }
        catch { Diagnostics.failed("decode " + path, error); throw error }
    }
    func uploadMaterial(_ target: String, url: URL) async throws -> LectureContext {
        let allowed=CharacterSet.urlQueryAllowed.subtracting(CharacterSet(charactersIn:"&=?+#"))
        let filename=url.lastPathComponent.addingPercentEncoding(withAllowedCharacters:allowed) ?? "lecture.pdf"
        let data=try await Task.detached { try Data(contentsOf:url,options:.mappedIfSafe) }.value
        guard data.count <= 40*1024*1024 else { throw Failure.message("Lecture files must be at most 40 MB") }
        let response=try await send("POST","/materials/"+target+"?filename="+filename,body:data,timeout:30)
        return try JSONDecoder().decode(LectureContext.self,from:response)
    }
    func removeMaterial(_ id: String) async throws { _ = try await send("DELETE","/material/"+id) }
    func exportAudio(_ id: String, to destination: URL) async throws {
        _ = try await send("POST", "/meeting/" + id + "/audio/export", body: encode(["destination": destination.path]), timeout: 3600)
    }
    func audioClip(_ id: String, start: Double, end: Double) async throws -> Data {
        try await send("GET", "/meeting/" + id + "/audio-clip?start=\(start)&end=\(end)")
    }
    func post<T: Encodable>(_ path: String, _ body: T) async throws { _ = try await send("POST", path, body: encode(body)) }
    func saveNotes(_ id: String, notes: String) async throws -> Meeting {
        let data = try await send("PATCH", "/meeting/" + id + "/notes", body: encode(["notes": notes]))
        return try JSONDecoder().decode(Meeting.self, from: data)
    }
    func renameMeeting(_ id: String, title: String) async throws { _ = try await send("PATCH", "/meeting/" + id, body: encode(["title": title])) }
    func reorderMeetings(_ ids: [String]) async throws { _ = try await send("PUT", "/meetings/order", body: encode(["ids": ids])) }
    func deleteMeeting(_ id: String) async throws { _ = try await send("DELETE", "/meeting/" + id) }
    func decideReview(_ id: String, proposal: Int, decision: String) async throws {
        _ = try await send("PATCH", "/meeting/" + id + "/review/" + String(proposal), body: encode(["decision": decision]))
    }
    func onlySpeaker(_ id: String, speaker: String?) async throws {
        struct Selection: Encodable { let speaker: String? }
        _ = try await send("PATCH", "/meeting/" + id + "/only-speaker", body: encode(Selection(speaker: speaker)))
    }
    func renameSpeaker(_ meeting: String, speaker: String, name: String) async throws {
        _ = try await send("PATCH", "/meeting/" + meeting + "/speaker", body: encode(["speaker": speaker, "name": name]))
    }
    func setLanguage(_ language: String) async throws { _ = try await send("PATCH", "/settings/language", body: encode(["language": language])) }
    func testReview(_ settings: AppSettings) async throws -> String {
        struct Result: Decodable { let message: String }
        let data = try await send("POST", "/settings/review/test", body: encode(settings), timeout: 55)
        return try JSONDecoder().decode(Result.self, from: data).message
    }
    func save(_ settings: AppSettings) async throws { _ = try await send("PUT", "/settings", body: encode(settings)) }
}
