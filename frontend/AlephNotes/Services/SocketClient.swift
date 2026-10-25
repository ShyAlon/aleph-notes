import Foundation
import Darwin

struct SocketClient: Sendable {
    let path: String
    func request(_ method: String, _ route: String, body: Data? = nil) async throws -> Data {
        try await Task.detached {
            let safeRoute = String(route.split(separator: "?").first ?? "")
            let started = Date()
            Diagnostics.logger.debug("request.started method=\(method, privacy: .public) route=\(safeRoute, privacy: .public)")
            let fd = socket(AF_UNIX, SOCK_STREAM, 0)
            guard fd >= 0 else { throw Failure.message("Cannot create local socket (errno \(errno))") }
            defer { Darwin.close(fd) }
            var timeout = timeval(tv_sec: 5, tv_usec: 0)
            setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, socklen_t(MemoryLayout.size(ofValue: timeout)))
            setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, socklen_t(MemoryLayout.size(ofValue: timeout)))
            var noSignal: Int32 = 1
            setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &noSignal, socklen_t(MemoryLayout.size(ofValue: noSignal)))
            var address = sockaddr_un()
            address.sun_family = sa_family_t(AF_UNIX)
            let bytes = Array(path.utf8) + [0]
            guard bytes.count <= MemoryLayout.size(ofValue: address.sun_path) else { throw Failure.message("Socket path too long") }
            withUnsafeMutableBytes(of: &address.sun_path) { target in target.copyBytes(from: bytes) }
            let connected = withUnsafePointer(to: &address) { ptr in
                ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.connect(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) }
            }
            guard connected == 0 else { throw Failure.message("Backend unavailable (errno \(errno)). Run scripts/run-backend.sh") }
            let payload = body ?? Data()
            var request = Data("\(method) \(route) HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\nContent-Type: application/json\r\nContent-Length: \(payload.count)\r\n\r\n".utf8)
            request.append(payload)
            try request.withUnsafeBytes { raw in
                var sent = 0
                while sent < raw.count {
                    let count = Darwin.write(fd, raw.baseAddress!.advanced(by: sent), raw.count - sent)
                    guard count > 0 else { throw Failure.message("Socket write failed (errno \(errno))") }
                    sent += count
                }
            }
            var response = Data(), buffer = [UInt8](repeating: 0, count: 8192)
            while true {
                let count = Darwin.read(fd, &buffer, buffer.count)
                if count == 0 { break }
                guard count > 0 else { throw Failure.message("Socket read failed or timed out (errno \(errno))") }
                response.append(contentsOf: buffer.prefix(count))
                guard response.count < 16_000_000 else { throw Failure.message("Response too large") }
            }
            guard let boundary = response.range(of: Data("\r\n\r\n".utf8)),
                  let headers = String(data: response[..<boundary.lowerBound], encoding: .utf8),
                  let status = headers.components(separatedBy: " ").dropFirst().first.flatMap(Int.init) else { throw Failure.message("Invalid backend response") }
            let requestID = headers.components(separatedBy: "\r\n").first { $0.lowercased().hasPrefix("x-request-id:") }?.split(separator: ":", maxSplits: 1).last.map { $0.trimmingCharacters(in: .whitespaces) } ?? "unknown"
            Diagnostics.logger.debug("request.completed method=\(method, privacy: .public) route=\(safeRoute, privacy: .public) status=\(status) request_id=\(requestID, privacy: .public) seconds=\(Date().timeIntervalSince(started))")
            let data = Data(response[boundary.upperBound...])
            guard (200..<300).contains(status) else {
                let message = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["detail"] as? String
                throw Failure.message("\(message ?? "Backend error") (HTTP \(status), request \(requestID))")
            }
            return data
        }.value
    }
}
enum Failure: LocalizedError {
    case message(String)
    var errorDescription: String? { if case let .message(text) = self { return text }; return nil }
}
