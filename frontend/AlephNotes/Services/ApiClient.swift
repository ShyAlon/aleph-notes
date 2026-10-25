import Foundation
struct ApiClient: Sendable {
    let socket: SocketClient
    init() {
        let directory = ProcessInfo.processInfo.environment["ALEPH_DATA_DIR"] ?? "~/Library/Application Support/AlephNotes"
        socket = SocketClient(path: (directory as NSString).expandingTildeInPath + "/backend.sock")
    }
    func get<T: Decodable>(_ path: String) async throws -> T {
        do { return try JSONDecoder().decode(T.self, from: await socket.request("GET", path)) }
        catch {
            Diagnostics.failed("GET " + String(path.split(separator: "?").first ?? ""), error)
            throw error
        }
    }
    func post<T: Encodable>(_ path: String, _ body: T) async throws {
        do { _ = try await socket.request("POST", path, body: JSONEncoder().encode(body)) }
        catch { Diagnostics.failed("POST " + path, error); throw error }
    }
    func renameMeeting(_ id: String, title: String) async throws {
        do { _ = try await socket.request("PATCH", "/meeting/" + id, body: JSONEncoder().encode(["title": title])) }
        catch { Diagnostics.failed("PATCH /meeting/" + id, error); throw error }
    }
    func deleteMeeting(_ id: String) async throws {
        do { _ = try await socket.request("DELETE", "/meeting/" + id) }
        catch { Diagnostics.failed("DELETE /meeting/" + id, error); throw error }
    }
    func decideReview(_ id: String, proposal: Int, decision: String) async throws {
        do { _ = try await socket.request("PATCH", "/meeting/" + id + "/review/" + String(proposal), body: JSONEncoder().encode(["decision": decision])) }
        catch { Diagnostics.failed("review decision", error); throw error }
    }
    func renameSpeaker(_ meeting: String, speaker: String, name: String) async throws {
        do { _ = try await socket.request("PATCH", "/meeting/" + meeting + "/speaker", body: JSONEncoder().encode(["speaker": speaker, "name": name])) }
        catch { Diagnostics.failed("rename speaker", error); throw error }
    }
    func save(_ settings: AppSettings) async throws {
        do { _ = try await socket.request("PUT", "/settings", body: JSONEncoder().encode(settings)) }
        catch { Diagnostics.failed("PUT /settings", error); throw error }
    }
}
