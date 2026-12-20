import Foundation
import Darwin

/// A private, unnamed socket pair. Process can pass a file descriptor as stderr.
/// The engine duplicates it with close-on-exec and redirects stderr before imports.
/// Only start exchanging control frames after the engine advertises support.
public final class PrivateChannel: @unchecked Sendable {
    private let parent: FileHandle
    let child: FileHandle
    private let lock = NSLock()
    private var closed = false

    public init?() {
        var pair = [Int32](repeating: -1, count: 2)
        guard socketpair(AF_UNIX, SOCK_STREAM, 0, &pair) == 0 else { return nil }
        parent = FileHandle(fileDescriptor: pair[0], closeOnDealloc: true)
        child = FileHandle(fileDescriptor: pair[1], closeOnDealloc: true)
        var timeout = timeval(tv_sec: 2, tv_usec: 0)
        let length = socklen_t(MemoryLayout.size(ofValue: timeout))
        guard pair.allSatisfy({ fcntl($0, F_SETFD, FD_CLOEXEC) == 0 }),
              fcntl(pair[0], F_SETNOSIGPIPE, 1) == 0,
              setsockopt(pair[0], SOL_SOCKET, SO_RCVTIMEO, &timeout, length) == 0,
              setsockopt(pair[0], SOL_SOCKET, SO_SNDTIMEO, &timeout, length) == 0 else { return nil }
    }

    public func close() {
        lock.lock()
        defer { lock.unlock() }
        if !closed {
            closed = true
            _ = shutdown(parent.fileDescriptor, SHUT_RDWR)
            try? parent.close()
        }
    }

    public func send(_ frame: Data) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        guard !closed, frame.count < 262144, !frame.contains(10) else { return false }
        do {
            try parent.write(contentsOf: frame + [10])
            var result: UInt8 = 0
            if Darwin.read(parent.fileDescriptor, &result, 1) == 1 && result <= 1 { return result == 1 }
        } catch {}
        closed = true
        _ = shutdown(parent.fileDescriptor, SHUT_RDWR)
        try? parent.close()
        return false
    }
}
