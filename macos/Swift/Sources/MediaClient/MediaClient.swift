import Foundation
import Darwin

public enum ClientError: Error {
    case disconnected, invalidMessage
}

public struct MediaClient {
    let root: URL
    public init(root: URL) { self.root = root }

    public func run(input: FileHandle, emit: (Data) throws -> Void) throws {
        let engine = Process()
        let commands = Pipe(), replies = Pipe(), errors = Pipe()
        engine.executableURL = root.appendingPathComponent(".venv-macos/bin/python")
        engine.arguments = ["-I", "-B", root.appendingPathComponent("macos/media_engine.py").path]
        engine.currentDirectoryURL = root
        engine.standardInput = commands
        engine.standardOutput = replies
        engine.standardError = errors
        let exited = DispatchSemaphore(value: 0)
        engine.terminationHandler = { _ in exited.signal() }
        try engine.run()
        let pid = engine.processIdentifier
        let identity = Self.childIdentity(pid)
        var cleanExit = false
        let writer = commands.fileHandleForWriting
        _ = fcntl(writer.fileDescriptor, F_SETNOSIGPIPE, 1)
        defer {
            try? writer.close()
            if !cleanExit, pid > 1, pid != getpgrp() {
                // A dead group leader can leave its children in the original group.
                let group = getpgid(pid)
                if group == -1 && errno == ESRCH {
                    kill(-pid, SIGKILL)
                } else if let identity, identity == Self.childIdentity(pid) {
                    kill(group == pid ? -pid : pid, SIGKILL)
                }
            }
        }
        try writer.write(contentsOf: Data("{\"id\":17,\"method\":\"hello\",\"params\":{\"major\":1}}\n".utf8))
        let output = replies.fileHandleForReading
        let diagnostics = errors.fileHandleForReading
        var diagnosticsClosed = false
        var responses = MessageReader(), requests = MessageReader()
        var ready = false, acknowledged = false
        var shutdownID: Int?
        let fd = writer.fileDescriptor
        guard fcntl(fd, F_SETFL, O_NONBLOCK) == 0 else { throw ClientError.disconnected }
        var pending = Data()

        func pollOnce() throws {
            var sources = [output, diagnostics, input].map {
                pollfd(fd: $0.fileDescriptor, events: Int16(POLLIN), revents: 0)
            }
            if diagnosticsClosed { sources[1].fd = -1 }
            if !ready || shutdownID != nil || !pending.isEmpty { sources[2].fd = -1 }
            sources.append(pollfd(fd: pending.isEmpty ? -1 : fd, events: Int16(POLLOUT), revents: 0))
            let count = poll(&sources, 4, ready && shutdownID == nil ? -1 : 10000)
            if count < 0 && errno == EINTR { return }
            guard count > 0 else { throw ClientError.disconnected }
            if sources[1].revents != 0 {
                // Never forward raw engine diagnostics to callers.
                diagnosticsClosed = diagnostics.availableData.isEmpty
            }
            if sources[0].revents != 0 {
                let chunk = output.availableData
                if chunk.isEmpty {
                    guard acknowledged else { throw ClientError.disconnected }
                    guard exited.wait(timeout: .now() + 2) == .success else {
                        throw ClientError.disconnected
                    }
                    guard engine.terminationStatus == 0 else { throw ClientError.disconnected }
                    cleanExit = true
                    return
                }
                for line in try responses.append(chunk) {
                    let decoder = JSONDecoder()
                    if !ready {
                        let hello = try decoder.decode(Reply<Hello>.self, from: line)
                        guard hello.id == 17, hello.result.major == 1 else {
                            throw ClientError.invalidMessage
                        }
                        ready = true
                    } else if let id = shutdownID, let ack = try? decoder.decode(Reply<Bool>.self, from: line),
                              ack.id == id, ack.result {
                        acknowledged = true
                    }
                    try emit(line)
                }
            }
            if sources[3].revents != 0 {
                let wrote = pending.withUnsafeBytes { Darwin.write(fd, $0.baseAddress, $0.count) }
                if wrote == pending.count {
                    // removeFirst advances a Data slice, keeping its prefix alive.
                    pending = Data()
                } else if wrote > 0 {
                    pending.removeFirst(wrote)
                } else if errno != EAGAIN && errno != EINTR {
                    throw ClientError.disconnected
                }
            }
            if sources[2].revents != 0 {
                var bytes = [UInt8](repeating: 0, count: 16384)
                let size = read(input.fileDescriptor, &bytes, bytes.count)
                if size < 0 && errno == EINTR { return }
                guard size >= 0 else { throw ClientError.disconnected }
                let chunk = Data(bytes.prefix(size))
                let lines = chunk.isEmpty && requests.isEmpty
                    ? [Data(#"{"id":23,"method":"shutdown","params":{}}"#.utf8)]
                    : try requests.append(chunk.isEmpty ? Data([10]) : chunk)
                for line in lines {
                    let request = try JSONDecoder().decode(Request.self, from: line)
                    pending.append(line)
                    pending.append(10)
                    if request.method == "shutdown" {
                        guard let fields = try JSONSerialization.jsonObject(with: line) as? [String: Any],
                              let id = fields["id"] as? NSNumber,
                              ["i", "q"].contains(String(cString: id.objCType)),
                              (0..<(1 << 53)).contains(request.id),
                              fields["params"] == nil || fields["params"] is [String: Any] else {
                            throw ClientError.invalidMessage
                        }
                        shutdownID = request.id
                        break
                    }
                }
            }
        }

        // This synchronous session has no run loop to drain Foundation's
        // temporary read buffers and decoded objects between messages.
        while !cleanExit {
            try autoreleasepool(invoking: pollOnce)
        }
    }

    private static func childIdentity(_ pid: pid_t) -> Int? {
        var keys = [CTL_KERN, KERN_PROC, KERN_PROC_PID, pid]
        var info = kinfo_proc()
        var length = MemoryLayout.size(ofValue: info)
        guard sysctl(&keys, 4, &info, &length, nil, 0) == 0, length > 0,
              info.kp_eproc.e_ppid == getpid() else { return nil }
        let start = info.kp_proc.p_starttime
        return start.tv_sec * 1_000_000 + Int(start.tv_usec)
    }

    private struct Hello: Decodable {
        let major: Int
        let capabilities: [String]
    }

    private struct Reply<Value: Decodable>: Decodable {
        let id: Int
        let result: Value
    }

    private struct Request: Decodable {
        let id: Int
        let method: String
    }
}

public struct MessageReader {
    private var pending = Data()
    var isEmpty: Bool { pending.isEmpty }
    public init() {}

    public mutating func append(_ chunk: Data) throws -> [Data] {
        pending.append(chunk)
        var lines = [Data]()
        while let newline = pending.firstIndex(of: 10) {
            lines.append(Data(pending[..<newline]))
            pending.removeSubrange(...newline)
        }
        guard pending.count <= 1_048_576 else { throw ClientError.invalidMessage }
        return lines
    }
}
