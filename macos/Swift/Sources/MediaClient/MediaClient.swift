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

    public func run(input: FileHandle, channel: PrivateChannel? = nil, emit: (Data) throws -> Void) throws {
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
        if let channel {
            engine.arguments?.append("--private-channel")
            engine.standardError = channel.child
            try errors.fileHandleForWriting.close()
        } else {
            engine.standardError = errors
        }
        let exited = DispatchSemaphore(value: 0)
        engine.terminationHandler = { _ in exited.signal() }
        defer { channel?.close() }
        try engine.run()
        try? channel?.child.close()
        let pid = engine.processIdentifier
        let identity = Self.childIdentity(pid)
        let runtime = LiveEngineRuntime(
            engine: engine,
            commands: commands,
            replies: replies,
            errors: errors,
            input: input,
            exited: exited,
            pid: pid,
            identity: identity
        )
        try run(using: runtime, emit: emit)
    }

    internal func run(using runtime: EngineRuntime, emit: (Data) throws -> Void) throws {
        var cleanExit = false
        defer {
            runtime.close(cleanExit: cleanExit)
        }
        try runtime.writeInitial(Data("{\"id\":17,\"method\":\"hello\",\"params\":{\"major\":1}}\n".utf8))
        var diagnosticsClosed = false
        var responses = MessageReader(), requests = MessageReader()
        var session = Session()
        var queued = ArraySlice<Data>()
        var pending = Data()
        // A relocated interpreter may take longer on its first native imports.
        // Only the initial hello gets this allowance. Keep command deadlines below.
        var deadline = runtime.now() + .seconds(30)

        func pollOnce() throws {
            // Python validates each raw frame, including ambiguous field types.
            // Wait only for its immediate response, never for a task to finish.
            if session.canSend, let line = queued.popFirst() {
                let fields = try? JSONSerialization.jsonObject(with: line) as? [String: Any]
                session.awaiting = Request(id: fields?["id"] as? Int, method: fields?["method"] as? String)
                pending = line
                pending.append(10)
                deadline = runtime.now() + .seconds(3)
            }
            var watching: EnginePollChannels = [.output]
            if !diagnosticsClosed { watching.insert(.diagnostics) }
            if session.canSend { watching.insert(.input) }
            if !pending.isEmpty { watching.insert(.writable) }
            // Unrelated events or stderr must not keep a stalled command alive.
            // Once accepted, a long-running task has no deadline here.
            var timeout: Int32 = -1
            if !session.canSend {
                let remaining = deadline - runtime.now()
                guard remaining > .zero else { throw ClientError.disconnected }
                timeout = Int32((remaining / .milliseconds(1)).rounded(.up))
            }
            let ready: EnginePollChannels
            switch runtime.poll(watching: watching, timeoutMilliseconds: timeout) {
            case .interrupted:
                return
            case .timedOut, .failed:
                throw ClientError.disconnected
            case .ready(let channels):
                ready = channels
            }
            if ready.contains(.diagnostics) {
                // Never forward raw engine diagnostics to callers.
                diagnosticsClosed = runtime.readDiagnostics().isEmpty
            }
            if ready.contains(.output) {
                let chunk = runtime.readOutput()
                if chunk.isEmpty {
                    guard let ack = session.shutdown, responses.isEmpty else { throw ClientError.disconnected }
                    guard runtime.waitForExit(timeout: .seconds(2)) == 0 else {
                        throw ClientError.disconnected
                    }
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
            if ready.contains(.writable) {
                switch runtime.writePending(pending) {
                case .wrote(let wrote):
                    if wrote == pending.count {
                        // removeFirst advances a Data slice, keeping its prefix alive.
                        pending = Data()
                        deadline = runtime.now() + .seconds(10)
                    } else if wrote > 0 {
                        pending.removeFirst(wrote)
                        deadline = runtime.now() + .seconds(3)
                    }
                case .wouldBlock:
                    break
                case .failed:
                    throw ClientError.disconnected
                }
            }
            if ready.contains(.input) {
                let chunk: Data
                switch runtime.readInput() {
                case .data(let data):
                    chunk = data
                case .interrupted:
                    return
                case .failed:
                    throw ClientError.disconnected
                }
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

    fileprivate static func childIdentity(_ pid: pid_t) -> Int? {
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
        private var listID: Int?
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
            case "parse", "cancel", "pause", "cover", "videoList":
                guard request.method != "pause" || openedLibrary else { throw ClientError.invalidMessage }
                guard try decoder.decode(Reply<Acceptance>.self, from: line).result.accepted else {
                    throw ClientError.invalidMessage
                }
                if request.method == "videoList" {
                    guard listID == nil else { throw ClientError.invalidMessage }
                    listID = id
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
            case "shutdown", "release", "stopList", "confirmList", "clearHistory", "removeHistory":
                guard openedLibrary || request.method == "confirmList" || request.method == "stopList" || request.method == "shutdown" || request.method == "release" else {
                    throw ClientError.invalidMessage
                }
                guard try decoder.decode(Reply<Bool>.self, from: line).result else {
                    throw ClientError.invalidMessage
                }
                if request.method == "shutdown" {
                    guard listID == nil, parseID == nil, downloads.isEmpty else { throw ClientError.disconnected }
                    shutdown = line
                }
            default:
                throw ClientError.invalidMessage
            }
        }

        private mutating func receiveEvent(_ name: String, _ line: Data) throws {
            switch name {
            case "list_items", "list_end":
                guard let listID, try decoder.decode(ListEvent.self, from: line).id == listID else {
                    throw ClientError.invalidMessage
                }
                if name == "list_end" { self.listID = nil }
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

    private struct ListEvent: Decodable { let id: Int }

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

internal struct EnginePollChannels: OptionSet {
    let rawValue: UInt8
    static let output = EnginePollChannels(rawValue: 1 << 0)
    static let diagnostics = EnginePollChannels(rawValue: 1 << 1)
    static let input = EnginePollChannels(rawValue: 1 << 2)
    static let writable = EnginePollChannels(rawValue: 1 << 3)
}

internal enum EnginePollOutcome {
    case ready(EnginePollChannels)
    case timedOut
    case interrupted
    case failed
}

internal enum EngineWriteOutcome {
    case wrote(Int)
    case wouldBlock
    case failed
}

internal enum EngineReadOutcome {
    case data(Data)
    case interrupted
    case failed
}

internal protocol EngineRuntime: AnyObject {
    func now() -> Duration
    func writeInitial(_ data: Data) throws
    func poll(watching: EnginePollChannels, timeoutMilliseconds: Int32) -> EnginePollOutcome
    func readDiagnostics() -> Data
    func readOutput() -> Data
    func writePending(_ data: Data) -> EngineWriteOutcome
    func readInput() -> EngineReadOutcome
    func waitForExit(timeout: Duration) -> Int32?
    func close(cleanExit: Bool)
}

private final class LiveEngineRuntime: EngineRuntime {
    private let engine: Process
    private let commands: Pipe
    private let replies: Pipe
    private let errors: Pipe
    private let writer: FileHandle
    private let output: FileHandle
    private let diagnostics: FileHandle
    private let input: FileHandle
    private let exited: DispatchSemaphore
    private let pid: pid_t
    private let identity: Int?
    private let origin = ContinuousClock.now

    init(
        engine: Process,
        commands: Pipe,
        replies: Pipe,
        errors: Pipe,
        input: FileHandle,
        exited: DispatchSemaphore,
        pid: pid_t,
        identity: Int?
    ) {
        self.engine = engine
        self.commands = commands
        self.replies = replies
        self.errors = errors
        self.writer = commands.fileHandleForWriting
        self.output = replies.fileHandleForReading
        self.diagnostics = errors.fileHandleForReading
        self.input = input
        self.exited = exited
        self.pid = pid
        self.identity = identity
        _ = fcntl(writer.fileDescriptor, F_SETNOSIGPIPE, 1)
    }

    func now() -> Duration {
        ContinuousClock.now - origin
    }

    func writeInitial(_ data: Data) throws {
        try writer.write(contentsOf: data)
        guard fcntl(writer.fileDescriptor, F_SETFL, O_NONBLOCK) == 0 else {
            throw ClientError.disconnected
        }
    }

    func poll(watching: EnginePollChannels, timeoutMilliseconds: Int32) -> EnginePollOutcome {
        var sources = [
            pollfd(fd: watching.contains(.output) ? output.fileDescriptor : -1, events: Int16(POLLIN), revents: 0),
            pollfd(fd: watching.contains(.diagnostics) ? diagnostics.fileDescriptor : -1, events: Int16(POLLIN), revents: 0),
            pollfd(fd: watching.contains(.input) ? input.fileDescriptor : -1, events: Int16(POLLIN), revents: 0),
            pollfd(fd: watching.contains(.writable) ? writer.fileDescriptor : -1, events: Int16(POLLOUT), revents: 0),
        ]
        let count = Darwin.poll(&sources, 4, timeoutMilliseconds)
        if count < 0 {
            return errno == EINTR ? .interrupted : .failed
        }
        if count == 0 {
            return .timedOut
        }
        var ready: EnginePollChannels = []
        if sources[0].revents != 0 { ready.insert(.output) }
        if sources[1].revents != 0 { ready.insert(.diagnostics) }
        if sources[2].revents != 0 { ready.insert(.input) }
        if sources[3].revents != 0 { ready.insert(.writable) }
        return .ready(ready)
    }

    func readDiagnostics() -> Data {
        diagnostics.availableData
    }

    func readOutput() -> Data {
        output.availableData
    }

    func writePending(_ data: Data) -> EngineWriteOutcome {
        let wrote = data.withUnsafeBytes { Darwin.write(writer.fileDescriptor, $0.baseAddress, $0.count) }
        if wrote > 0 || wrote == data.count {
            return .wrote(wrote)
        }
        if errno == EAGAIN || errno == EINTR {
            return .wouldBlock
        }
        return .failed
    }

    func readInput() -> EngineReadOutcome {
        var bytes = [UInt8](repeating: 0, count: 16384)
        let size = Darwin.read(input.fileDescriptor, &bytes, bytes.count)
        if size < 0 {
            return errno == EINTR ? .interrupted : .failed
        }
        return .data(Data(bytes.prefix(size)))
    }

    func waitForExit(timeout: Duration) -> Int32? {
        let nanos = timeout.components.seconds * 1_000_000_000 + timeout.components.attoseconds / 1_000_000_000
        guard exited.wait(timeout: .now() + .nanoseconds(Int(clamping: nanos))) == .success else {
            return nil
        }
        return engine.terminationStatus
    }

    func close(cleanExit: Bool) {
        try? writer.close()
        if !cleanExit, pid > 1, pid != getpgrp() {
            // A dead group leader can leave its children in the original group.
            let group = getpgid(pid)
            if group == -1 && errno == ESRCH {
                kill(-pid, SIGKILL)
            } else if let identity, identity == MediaClient.childIdentity(pid) {
                kill(group == pid ? -pid : pid, SIGKILL)
            }
        }
    }
}
