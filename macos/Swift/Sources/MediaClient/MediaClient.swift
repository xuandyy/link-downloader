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
        try engine.run()
        let writer = commands.fileHandleForWriting
        defer {
            try? writer.close()
            if engine.isRunning { engine.terminate() }
            engine.waitUntilExit()
        }
        try writer.write(contentsOf: Data("{\"id\":17,\"method\":\"hello\",\"params\":{\"major\":1}}\n".utf8))
        let output = replies.fileHandleForReading
        let diagnostics = errors.fileHandleForReading
        var responses = MessageReader(), requests = MessageReader()
        var ready = false, closing = false, acknowledged = false
        while true {
            var sources = [output, diagnostics, input].map {
                pollfd(fd: $0.fileDescriptor, events: Int16(POLLIN), revents: 0)
            }
            if !ready || closing { sources[2].fd = -1 }
            let count = poll(&sources, 3, ready && !closing ? -1 : 10000)
            if count < 0 && errno == EINTR { continue }
            guard count > 0 else { throw ClientError.disconnected }
            if sources[1].revents != 0 {
                // Never forward raw engine diagnostics to callers.
                _ = diagnostics.availableData
            }
            if sources[0].revents != 0 {
                let chunk = output.availableData
                if chunk.isEmpty {
                    guard acknowledged else { throw ClientError.disconnected }
                    engine.waitUntilExit()
                    guard engine.terminationStatus == 0 else { throw ClientError.disconnected }
                    return
                }
                for line in try responses.append(chunk) {
                    let reply = try object(line)
                    if !ready {
                        guard reply["id"] as? Int == 17,
                              let result = reply["result"] as? [String: Any],
                              result["major"] as? Int == 1,
                              result["capabilities"] is [String] else { throw ClientError.invalidMessage }
                        ready = true
                    }
                    if closing && reply["result"] as? Bool == true { acknowledged = true }
                    try emit(line)
                }
            }
            if sources[2].revents != 0 {
                let chunk = input.availableData
                let lines = chunk.isEmpty
                    ? [Data(#"{"id":23,"method":"shutdown","params":{}}"#.utf8)]
                    : try requests.append(chunk)
                for line in lines {
                    let request = try object(line)
                    try writer.write(contentsOf: line + Data([10]))
                    if request["method"] as? String == "shutdown" {
                        closing = true
                        break
                    }
                }
            }
        }
    }

    private func object(_ line: Data) throws -> [String: Any] {
        guard let value = try JSONSerialization.jsonObject(with: line) as? [String: Any]
        else { throw ClientError.invalidMessage }
        return value
    }
}

public struct MessageReader {
    private var pending = Data()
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
