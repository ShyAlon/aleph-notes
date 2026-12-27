import Foundation
import Darwin

/// Probe the existing backend's lifetime lock without acquiring ownership.
enum BackendLock {
    static func isHeld(at path: String) throws -> Bool {
        let fd = Darwin.open(path, O_RDONLY)
        if fd < 0 {
            if errno == ENOENT { return false }
            throw Failure.message("Cannot inspect the backend lock (errno \(errno))")
        }
        defer { Darwin.close(fd) }
        if flock(fd, LOCK_SH | LOCK_NB) == 0 {
            flock(fd, LOCK_UN)
            return false
        }
        if errno == EWOULDBLOCK || errno == EAGAIN { return true }
        throw Failure.message("Cannot inspect the backend lock (errno \(errno))")
    }
}
