import Foundation
import Darwin

public enum ClientError: Error {
    case disconnected, invalidMessage
}

public struct MediaClient {
    let root: URL
    let library: URL?
    let allowLoopbackSamples: Bool

    public init(root: URL, library: URL? = nil, allowLoopbackSamples: Bool = false) {
        self.root = root
        self.library = library
        self.allowLoopbackSamples = allowLoopbackSamples
    }

    public func run(input: FileHandle, emit: (Data) throws -> Void) throws {
        let engine = Process()
        let commands = Pipe(), replies = Pipe(), errors = Pipe()
        engine.executableURL = root.appendingPathComponent(".venv-macos/bin/python")
        engine.arguments = ["-I", "-B", root.appendingPathComponent("macos/engine/media_engine.py").path]
        if let library {
            // Foundation may shorten /private/var to /var. Canonicalize only the
            // trusted parent. Python must reject a symlink at the library itself.
            let parent = library.deletingLastPathComponent()
            guard library.isFileURL, let resolved = realpath(parent.path, nil) else {
                throw ClientError.invalidMessage
            }
            defer { free(resolved) }
            let path = String(cString: resolved) + "/" + library.lastPathComponent
            engine.arguments?.append(contentsOf: ["--library", path])
            if allowLoopbackSamples { engine.arguments?.append("--allow-loopback-samples") }
        }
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
        var session = Session()
        var queued = ArraySlice<Data>()
        let fd = writer.fileDescriptor
        guard fcntl(fd, F_SETFL, O_NONBLOCK) == 0 else { throw ClientError.disconnected }
        var pending = Data()
        // A relocated interpreter may take longer on its first native imports.
        // Only the initial hello gets this allowance. Keep command deadlines below.
        var deadline = ContinuousClock.now + .seconds(30)

        func pollOnce() throws {
            // Python validates each raw frame, including ambiguous field types.
            // Wait only for its immediate response, never for a task to finish.
            if session.canSend, let line = queued.popFirst() {
                let fields = try? JSONSerialization.jsonObject(with: line) as? [String: Any]
                session.awaiting = Request(id: fields?["id"] as? Int, method: fields?["method"] as? String)
                pending = line
                pending.append(10)
                deadline = .now + .seconds(3)
            }
            var sources = [output, diagnostics, input].map {
                pollfd(fd: $0.fileDescriptor, events: Int16(POLLIN), revents: 0)
            }
            if diagnosticsClosed { sources[1].fd = -1 }
            if !session.canSend { sources[2].fd = -1 }
            sources.append(pollfd(fd: pending.isEmpty ? -1 : fd, events: Int16(POLLOUT), revents: 0))
            // Unrelated events or stderr must not keep a stalled command alive.
            // Once accepted, a long-running task has no deadline here.
            var timeout: Int32 = -1
            if !session.canSend {
                let remaining = deadline - ContinuousClock.now
                guard remaining > .zero else { throw ClientError.disconnected }
                timeout = Int32((remaining / .milliseconds(1)).rounded(.up))
            }
            let count = poll(&sources, 4, timeout)
            if count < 0 && errno == EINTR { return }
            guard count > 0 else { throw ClientError.disconnected }
            if sources[1].revents != 0 {
                // Never forward raw engine diagnostics to callers.
                diagnosticsClosed = diagnostics.availableData.isEmpty
            }
            if sources[0].revents != 0 {
                let chunk = output.availableData
                if chunk.isEmpty {
                    guard let ack = session.shutdown, responses.isEmpty else { throw ClientError.disconnected }
                    guard exited.wait(timeout: .now() + 2) == .success else {
                        throw ClientError.disconnected
                    }
                    guard engine.terminationStatus == 0 else { throw ClientError.disconnected }
                    cleanExit = true
                    try emit(ack)
                    return
                }
                for line in try responses.append(chunk) {
                    try session.receive(line, writing: !pending.isEmpty)
                    // Confirm shutdown only after a clean, frame-aligned EOF and actual exit.
                    if session.shutdown == nil && !session.discard { try emit(line) }
                }
            }
            if sources[3].revents != 0 {
                let wrote = pending.withUnsafeBytes { Darwin.write(fd, $0.baseAddress, $0.count) }
                if wrote == pending.count {
                    // removeFirst advances a Data slice, keeping its prefix alive.
                    pending = Data()
                    deadline = .now + .seconds(10)
                } else if wrote > 0 {
                    pending.removeFirst(wrote)
                    deadline = .now + .seconds(3)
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
                queued = lines[...]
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

    // A request gets an immediate reply. Parse and download additionally
    // promise terminal events, which may interleave with any later request.
    private struct Session {
        var awaiting: Request? = Request(id: 17, method: "hello")
        var shutdown: Data?
        var canSend: Bool { awaiting == nil && shutdown == nil }
        private var handshake = true
        private var supportsJobs = false
        private var openedLibrary = false
        private var parseID: Int?
        private var items = 0
        private var downloads = Set<String>()
        private var attempts = [String: JobAttempt]()
        var discard = false
        private let decoder = JSONDecoder()

        // JSONSerialization and JSONDecoder can choose different occurrences
        // of duplicate keys. In valid JSON every unquoted colon introduces one
        // member. A smaller decoded count means an ambiguous frame.
        private func unambiguous(_ line: Data, _ fields: [String: Any]) -> Bool {
            func members(_ value: Any) -> Int {
                if let object = value as? [String: Any] {
                    return object.values.reduce(object.count) { $0 + members($1) }
                }
                if let list = value as? [Any] {
                    return list.reduce(0) { $0 + members($1) }
                }
                return 0
            }
            var quoted = false, escaped = false, count = 0
            for byte in line {
                if escaped { escaped = false }
                else if quoted && byte == 92 { escaped = true }
                else if byte == 34 { quoted.toggle() }
                else if !quoted && byte == 58 { count += 1 }
            }
            return count == members(fields)
        }

        mutating func receive(_ line: Data, writing: Bool) throws {
            discard = false
            guard shutdown == nil, !line.contains(0),
                  let fields = try JSONSerialization.jsonObject(with: line) as? [String: Any],
                  unambiguous(line, fields) else {
                throw ClientError.invalidMessage
            }
            if let event = fields["event"] {
                guard !handshake, let name = event as? String else { throw ClientError.invalidMessage }
                try receiveEvent(name, line)
                return
            }
            guard !writing, let request = awaiting else { throw ClientError.invalidMessage }
            awaiting = nil
            if let error = fields["error"] {
                guard !handshake, fields["result"] == nil,
                      let code = (error as? [String: Any])?["code"] as? String, !code.isEmpty,
                      (fields["id"] is NSNull && code == "invalid_request") ||
                      (fields["id"] as? Int == request.id && request.id != nil) else {
                    throw ClientError.invalidMessage
                }
                return
            }
            guard let id = request.id, fields["id"] as? Int == id, (0..<(1 << 53)).contains(id) else {
                throw ClientError.invalidMessage
            }
            switch request.method {
            case "hello":
                let hello = try decoder.decode(Reply<Hello>.self, from: line).result
                guard hello.major == 1, hello.credentials != true else {
                    throw ClientError.invalidMessage
                }
                supportsJobs = hello.capabilities.contains("jobsV1") && hello.credentials == false
                handshake = false
            case "openLibrary", "settings":
                guard supportsJobs, openedLibrary == (request.method == "settings") else {
                    throw ClientError.invalidMessage
                }
                _ = try decoder.decode(Reply<LibrarySettings>.self, from: line)
                openedLibrary = true
            case "resolve":
                let url = try decoder.decode(Reply<Resolved>.self, from: line).result.url
                guard !url.isEmpty else { throw ClientError.invalidMessage }
            case "parse", "cancel", "pause", "cover":
                guard request.method != "pause" || openedLibrary else { throw ClientError.invalidMessage }
                guard try decoder.decode(Reply<Acceptance>.self, from: line).result.accepted else {
                    throw ClientError.invalidMessage
                }
                if request.method == "parse" {
                    guard parseID == nil else { throw ClientError.invalidMessage }
                    parseID = id
                    items = 0
                }
            case "jobs", "history":
                guard openedLibrary, let payload = fields["result"] as? [String: Any],
                      payload["items"] is [[String: Any]] else { throw ClientError.invalidMessage }
            case "download", "reconcile", "continue", "retry":
                guard request.method == "download" || openedLibrary else { throw ClientError.invalidMessage }
                guard case .accepted(_, let task) = try decoder.decode(DownloadEvent.self, from: line),
                      !task.isEmpty, downloads.insert(task).inserted else { throw ClientError.invalidMessage }
                if openedLibrary {
                    let attempt = try decoder.decode(JobAttempt.Reply.self, from: line).result
                    guard attempt.valid else { throw ClientError.invalidMessage }
                    attempts[task] = attempt
                }
            case "shutdown", "release", "clearHistory", "removeHistory":
                guard openedLibrary || request.method == "shutdown" || request.method == "release" else {
                    throw ClientError.invalidMessage
                }
                guard try decoder.decode(Reply<Bool>.self, from: line).result else {
                    throw ClientError.invalidMessage
                }
                if request.method == "shutdown" {
                    guard parseID == nil, downloads.isEmpty else { throw ClientError.disconnected }
                    shutdown = line
                }
            default:
                throw ClientError.invalidMessage
            }
        }

        private mutating func receiveEvent(_ name: String, _ line: Data) throws {
            switch name {
            case "item", "parse_end":
                switch try decoder.decode(ParseEvent.self, from: line) {
                case .item(let id, _) where id == parseID:
                    items += 1
                case .finished(let id, let count, _) where id == parseID && count == items:
                    parseID = nil
                default:
                    throw ClientError.invalidMessage
                }
            case "task":
                let event = try decoder.decode(DownloadEvent.self, from: line)
                if openedLibrary {
                    let current = try decoder.decode(JobAttempt.self, from: line)
                    guard current.valid else { throw ClientError.invalidMessage }
                    guard let previous = attempts[current.taskId], previous.jobId == current.jobId,
                          previous.version <= current.version else { discard = true; return }
                    if case .progress = event {
                        attempts[current.taskId] = current
                    } else {
                        guard current.version > previous.version else { discard = true; return }
                        attempts.removeValue(forKey: current.taskId)
                    }
                }
                switch event {
                case .paused(let task):
                    guard openedLibrary, downloads.remove(task) != nil else { throw ClientError.invalidMessage }
                case .progress(let task, _, _, _):
                    guard downloads.contains(task) else { throw ClientError.invalidMessage }
                case .delivered(let task, _), .deliveredWithGaps(let task, _, _, _),
                     .failed(let task, _), .cancelled(let task, _):
                    guard downloads.remove(task) != nil else { throw ClientError.invalidMessage }
                default:
                    throw ClientError.invalidMessage
                }
            default:
                break // Preserve forward-compatible event types.
            }
        }
    }

    private struct Resolved: Decodable { let url: String }

    private struct Acceptance: Decodable {
        let accepted: Bool
    }

    private struct Hello: Decodable {
        let major: Int
        let capabilities: [String]
        let credentials: Bool?
    }

    private struct Reply<Value: Decodable>: Decodable {
        let id: Int
        let result: Value
    }

    private struct Request {
        let id: Int?
        let method: String?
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
            guard newline - pending.startIndex < 1_048_576 else { throw ClientError.invalidMessage }
            lines.append(Data(pending[..<newline]))
            pending.removeSubrange(...newline)
        }
        guard pending.count <= 1_048_576 else { throw ClientError.invalidMessage }
        return lines
    }
}
