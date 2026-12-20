import XCTest
@testable import MediaClient

final class MediaClientTests: XCTestCase {
    let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent()

    func testRealHandshake() throws {
        let samples = try JSONSerialization.jsonObject(
            with: Data(contentsOf: root.appendingPathComponent("macos/tests/media_protocol.json"))
        ) as! [String: [String: Any]]
        var replies = [NSDictionary]()
        let pipe = Pipe()
        try pipe.fileHandleForWriting.close()
        try MediaClient(root: root).run(input: pipe.fileHandleForReading) { line in
            replies.append(try JSONSerialization.jsonObject(with: line) as! NSDictionary)
        }
        XCTAssertEqual(replies.count, 2)
        guard replies.count == 2 else { return }
        XCTAssertEqual(replies[0], samples["hello"]?["reply"] as? NSDictionary)
        XCTAssertEqual(replies[1], samples["shutdown"]?["reply"] as? NSDictionary)
    }
}

extension MediaClientTests {
    func testFragmentAndMultipleLines() throws {
        var reader = MessageReader()
        let first = Data("{\"title\":\"视频\"}".utf8)
        XCTAssertTrue(try reader.append(first.prefix(11)).isEmpty)
        let rest = first.dropFirst(11) + Data("\n{}\n".utf8)
        XCTAssertEqual(try reader.append(rest), [first, Data("{}".utf8)])
    }

    func testFrameLimitAlsoAppliesToTerminatedLines() throws {
        var reader = MessageReader()
        var input = Data(repeating: 65, count: 1_048_576)
        input.append(10)
        XCTAssertThrowsError(try reader.append(input))
    }

    func testExplicitShutdown() throws {
        let pipe = Pipe()
        try pipe.fileHandleForWriting.write(contentsOf: Data("{\"id\":72,\"method\":\"shutdown\"}\n".utf8))
        var ids = [Int]()
        try MediaClient(root: root).run(input: pipe.fileHandleForReading) { line in
            let message = try JSONSerialization.jsonObject(with: line) as! NSDictionary
            ids.append(message["id"] as! Int)
        }
        XCTAssertEqual(ids, [17, 72])
    }
}

extension MediaClientTests {
    private func fixture(_ script: String) throws -> URL {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let fm = FileManager.default
        try fm.createDirectory(at: folder.appendingPathComponent("macos/engine"), withIntermediateDirectories: true)
        addTeardownBlock { try fm.removeItem(at: folder) }
        try fm.createSymbolicLink(at: folder.appendingPathComponent(".venv-macos"),
                                  withDestinationURL: root.appendingPathComponent(".venv-macos"))
        try script.write(to: folder.appendingPathComponent("macos/engine/media_engine.py"),
                         atomically: true, encoding: .utf8)
        return folder
    }

    func testColdLaunchCanFinishAfterOrdinaryCommandDeadline() throws {
        // On a newly moved app the first import of native modules took 11.43 s.
        // 1) Initial hello succeeding at 11.43 s (above 10 s command deadline, below 30 s hello deadline) succeeds.
        do {
            let runtime = VirtualEngineRuntime()
            runtime.scheduleInput(at: .zero, data: Data())
            runtime.exitAfterEOF = .milliseconds(10)
            runtime.onCommandReceived = { line, rt in
                let frame = try? JSONSerialization.jsonObject(with: line) as? [String: Any]
                switch frame?["method"] as? String {
                case "hello":
                    rt.scheduleOutput(
                        at: rt.currentTime + .milliseconds(11_430),
                        data: Data(#"{"id":17,"result":{"major":1,"capabilities":[]}}"#.utf8) + Data([10])
                    )
                case "shutdown":
                    rt.scheduleOutput(
                        at: rt.currentTime + .milliseconds(10),
                        data: Data(#"{"id":23,"result":true}"#.utf8) + Data([10])
                    )
                    rt.scheduleOutput(at: rt.currentTime + .milliseconds(10), data: Data())
                default:
                    break
                }
            }
            var ids = [Int]()
            try MediaClient(root: root).run(using: runtime) { line in
                let reply = try JSONSerialization.jsonObject(with: line) as! NSDictionary
                ids.append(reply["id"] as! Int)
            }
            XCTAssertEqual(ids, [17, 23])
            XCTAssertGreaterThanOrEqual(runtime.currentTime, .milliseconds(11_430))
            XCTAssertLessThan(runtime.currentTime, .seconds(30))
            XCTAssertTrue(runtime.closedCleanly)
            XCTAssertFalse(runtime.terminated)
        }

        // 2) Initial hello timing out past 30.0 s fails with disconnected and terminates the engine.
        do {
            let runtime = VirtualEngineRuntime()
            runtime.onCommandReceived = { line, rt in
                let frame = try? JSONSerialization.jsonObject(with: line) as? [String: Any]
                if frame?["method"] as? String == "hello" {
                    rt.scheduleOutput(
                        at: rt.currentTime + .milliseconds(30_010),
                        data: Data(#"{"id":17,"result":{"major":1,"capabilities":[]}}"#.utf8) + Data([10])
                    )
                }
            }
            var emitted = [Data]()
            XCTAssertThrowsError(try MediaClient(root: root).run(using: runtime) { emitted.append($0) }) { error in
                XCTAssertEqual(error as? ClientError, .disconnected)
            }
            XCTAssertTrue(emitted.isEmpty)
            XCTAssertEqual(runtime.currentTime, .seconds(30))
            XCTAssertTrue(runtime.terminated)
            XCTAssertFalse(runtime.closedCleanly)
        }

        // 3) Ordinary command after hello succeeds before 10.0 s (9.99 s) and fails past 10.0 s (10.01 s).
        do {
            let runtime = VirtualEngineRuntime()
            runtime.scheduleInput(
                at: .zero,
                data: Data(#"{"id":42,"method":"resolve","params":{"url":"https://example.com"}}"#.utf8) + Data([10])
            )
            runtime.scheduleInput(at: .zero, data: Data())
            runtime.exitAfterEOF = .milliseconds(10)
            runtime.onCommandReceived = { line, rt in
                let frame = try? JSONSerialization.jsonObject(with: line) as? [String: Any]
                switch frame?["method"] as? String {
                case "hello":
                    rt.scheduleOutput(
                        at: rt.currentTime + .milliseconds(10),
                        data: Data(#"{"id":17,"result":{"major":1,"capabilities":[]}}"#.utf8) + Data([10])
                    )
                case "resolve":
                    rt.scheduleOutput(
                        at: rt.currentTime + .milliseconds(9_990),
                        data: Data(#"{"id":42,"result":{"url":"https://example.com"}}"#.utf8) + Data([10])
                    )
                case "shutdown":
                    rt.scheduleOutput(
                        at: rt.currentTime + .milliseconds(10),
                        data: Data(#"{"id":23,"result":true}"#.utf8) + Data([10])
                    )
                    rt.scheduleOutput(at: rt.currentTime + .milliseconds(10), data: Data())
                default:
                    break
                }
            }
            var ids = [Int]()
            try MediaClient(root: root).run(using: runtime) { line in
                let reply = try JSONSerialization.jsonObject(with: line) as! NSDictionary
                ids.append(reply["id"] as! Int)
            }
            XCTAssertEqual(ids, [17, 42, 23])
            XCTAssertTrue(runtime.closedCleanly)
            XCTAssertFalse(runtime.terminated)
        }

        do {
            let runtime = VirtualEngineRuntime()
            runtime.scheduleInput(
                at: .zero,
                data: Data(#"{"id":42,"method":"resolve","params":{"url":"https://example.com"}}"#.utf8) + Data([10])
            )
            runtime.scheduleInput(at: .zero, data: Data())
            var resolveSentAt: Duration?
            runtime.onCommandReceived = { line, rt in
                let frame = try? JSONSerialization.jsonObject(with: line) as? [String: Any]
                switch frame?["method"] as? String {
                case "hello":
                    rt.scheduleOutput(
                        at: rt.currentTime + .milliseconds(10),
                        data: Data(#"{"id":17,"result":{"major":1,"capabilities":[]}}"#.utf8) + Data([10])
                    )
                case "resolve":
                    resolveSentAt = rt.currentTime
                    rt.scheduleOutput(
                        at: rt.currentTime + .milliseconds(10_010),
                        data: Data(#"{"id":42,"result":{"url":"https://example.com"}}"#.utf8) + Data([10])
                    )
                default:
                    break
                }
            }
            var ids = [Int]()
            XCTAssertThrowsError(try MediaClient(root: root).run(using: runtime) { line in
                let reply = try JSONSerialization.jsonObject(with: line) as! NSDictionary
                ids.append(reply["id"] as! Int)
            }) { error in
                XCTAssertEqual(error as? ClientError, .disconnected)
            }
            XCTAssertEqual(ids, [17])
            let sentAt = try XCTUnwrap(resolveSentAt)
            XCTAssertEqual(runtime.currentTime - sentAt, .seconds(10))
            XCTAssertTrue(runtime.terminated)
            XCTAssertFalse(runtime.closedCleanly)
        }
    }

    func testRejectsWrongAcknowledgement() throws {
        for ack in [#"{"id":999,"result":true}"#, #"{"id":23,"result":1}"#] {
            let folder = try fixture("""
            input()
            print('{"id":17,"result":{"major":1,"capabilities":[]}}', flush=True)
            input()
            print('\(ack)')
            """)
            let pipe = Pipe()
            try pipe.fileHandleForWriting.close()
            XCTAssertThrowsError(try MediaClient(root: folder).run(input: pipe.fileHandleForReading) { _ in })
        }
    }
}

extension MediaClientTests {
    func testKilledEngineAndExplicitRestart() throws {
        let folder = try fixture("""
        import os, signal, subprocess, pathlib
        if os.getpgrp() != os.getpid():
            os.setpgid(0,0)
        input()
        print('{"id":17,"result":{"major":1,"capabilities":[]}}', flush=True)
        marker = pathlib.Path("helper")
        if not marker.exists():
            helper = subprocess.Popen(["/bin/sleep", "10"], stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            marker.write_text(str(helper.pid))
            os.kill(os.getpid(), signal.SIGKILL)
        input()
        print('{"id":23,"result":true}')
        """)
        let client = MediaClient(root: folder)
        let pipe = Pipe()
        var first = 0
        XCTAssertThrowsError(try client.run(input: pipe.fileHandleForReading) { _ in first += 1 })
        XCTAssertEqual(first, 1)
        let pid = try XCTUnwrap(Int32(String(contentsOf: folder.appendingPathComponent("helper"), encoding: .utf8)))
        for _ in 0..<100 where kill(pid, 0) == 0 { usleep(10000) }
        XCTAssertEqual(kill(pid, 0), -1)
        try pipe.fileHandleForWriting.close()
        var second = 0
        try client.run(input: pipe.fileHandleForReading) { _ in second += 1 }
        XCTAssertEqual(second, 2)
    }
}

extension MediaClientTests {
    func testConcurrentTraffic() throws {
        let folder = try fixture("""
        import threading, pathlib
        import signal
        signal.alarm(10)
        input()
        print('{"id":17,"result":{"major":1,"capabilities":[]}}', flush=True)
        def send():
            for n in range(2048):
                print('{"event":"test","text":"'+'a'*512+'"}')
            print('{"event":"done"}', flush=True)
        thread = threading.Thread(target=send)
        thread.start()
        thread.join(3)
        if thread.is_alive(): pathlib.Path("blocked").touch()
        input()
        thread.join()
        print('{"id":1,"error":{"code":"unknown_method"}}', flush=True)
        input()
        print('{"id":23,"result":true}')
        """)
        let file = folder.appendingPathComponent("requests")
        try ("{\"id\":1,\"method\":\"test\",\"value\":\"" + String(repeating: "a", count: 500000) + "\"}\n")
            .write(to: file, atomically: true, encoding: .utf8)
        let input = try FileHandle(forReadingFrom: file)
        defer { try? input.close() }
        var received = 0
        try MediaClient(root: folder).run(input: input) { _ in received += 1 }
        XCTAssertEqual(received, 2052)
        XCTAssertFalse(FileManager.default.fileExists(atPath: folder.appendingPathComponent("blocked").path))
    }
}

extension MediaClientTests {
    func testAckRequiresActualExit() throws {
        func makeRuntime(exitAfterEOF: Duration?, exitStatus: Int32 = 0) -> VirtualEngineRuntime {
            let runtime = VirtualEngineRuntime()
            runtime.scheduleInput(at: .zero, data: Data())
            runtime.exitAfterEOF = exitAfterEOF
            runtime.exitStatus = exitStatus
            runtime.onCommandReceived = { line, rt in
                let frame = try? JSONSerialization.jsonObject(with: line) as? [String: Any]
                switch frame?["method"] as? String {
                case "hello":
                    rt.scheduleOutput(
                        at: rt.currentTime,
                        data: Data(#"{"id":17,"result":{"major":1,"capabilities":[]}}"#.utf8) + Data([10])
                    )
                case "shutdown":
                    rt.scheduleOutput(
                        at: rt.currentTime,
                        data: Data(#"{"id":23,"result":true}"#.utf8) + Data([10])
                    )
                    rt.scheduleOutput(at: rt.currentTime, data: Data())
                default:
                    break
                }
            }
            return runtime
        }

        // 1) Engine does not exit within 2.0 s after clean stdout EOF -> disconnect & kill without emitting ack.
        do {
            let runtime = makeRuntime(exitAfterEOF: .seconds(4))
            var ids = [Int]()
            XCTAssertThrowsError(try MediaClient(root: root).run(using: runtime) { line in
                let reply = try JSONSerialization.jsonObject(with: line) as! NSDictionary
                ids.append(reply["id"] as! Int)
            }) { error in
                XCTAssertEqual(error as? ClientError, .disconnected)
            }
            XCTAssertEqual(ids, [17])
            XCTAssertEqual(runtime.exitWaitTimeouts, [.seconds(2)])
            XCTAssertEqual(runtime.currentTime, .seconds(2))
            XCTAssertTrue(runtime.terminated)
            XCTAssertFalse(runtime.closedCleanly)
        }

        // 2) Engine exits cleanly (status 0) before 2.0 s -> succeeds and emits ack.
        do {
            let runtime = makeRuntime(exitAfterEOF: .milliseconds(1_990), exitStatus: 0)
            var ids = [Int]()
            try MediaClient(root: root).run(using: runtime) { line in
                let reply = try JSONSerialization.jsonObject(with: line) as! NSDictionary
                ids.append(reply["id"] as! Int)
            }
            XCTAssertEqual(ids, [17, 23])
            XCTAssertEqual(runtime.exitWaitTimeouts, [.seconds(2)])
            XCTAssertEqual(runtime.currentTime, .milliseconds(1_990))
            XCTAssertTrue(runtime.closedCleanly)
            XCTAssertFalse(runtime.terminated)
        }

        // 3) Engine exits with non-zero status before 2.0 s -> disconnect without emitting ack.
        do {
            let runtime = makeRuntime(exitAfterEOF: .milliseconds(100), exitStatus: 1)
            var ids = [Int]()
            XCTAssertThrowsError(try MediaClient(root: root).run(using: runtime) { line in
                let reply = try JSONSerialization.jsonObject(with: line) as! NSDictionary
                ids.append(reply["id"] as! Int)
            }) { error in
                XCTAssertEqual(error as? ClientError, .disconnected)
            }
            XCTAssertEqual(ids, [17])
            XCTAssertTrue(runtime.terminated)
            XCTAssertFalse(runtime.closedCleanly)
        }
    }

    func testWriteTimeoutRequiresStalledBytes() throws {
        let largePayload = Data(
            (#"{"id":72,"method":"future","text":""# + String(repeating: "x", count: 524_288) + "\"}\n").utf8
        )

        // Case A: Stalled write with noisy stderr (every 0.2 s) and EAGAIN must not reset the 3.0 s deadline.
        do {
            let runtime = VirtualEngineRuntime()
            runtime.writablePolicy = .stalled(eagainAt: [.milliseconds(1_500)])
            runtime.scheduleInput(at: .zero, data: largePayload)
            runtime.scheduleInput(at: .zero, data: Data())
            for tick in 1...24 {
                runtime.scheduleDiagnostics(at: .milliseconds(Int64(tick) * 200), data: Data("busy\n".utf8))
            }
            runtime.onCommandReceived = { line, rt in
                let frame = try? JSONSerialization.jsonObject(with: line) as? [String: Any]
                if frame?["method"] as? String == "hello" {
                    rt.scheduleOutput(
                        at: rt.currentTime,
                        data: Data(#"{"id":17,"result":{"major":1,"capabilities":[]}}"#.utf8) + Data([10])
                    )
                }
            }
            var emitted = [Data]()
            XCTAssertThrowsError(try MediaClient(root: root).run(using: runtime) { emitted.append($0) }) { error in
                XCTAssertEqual(error as? ClientError, .disconnected)
            }
            XCTAssertEqual(runtime.currentTime, .seconds(3))
            XCTAssertEqual(runtime.eagainCount, 1)
            // Verify client stayed alive and drained stderr right up to the 3.0 s deadline, then stopped.
            XCTAssertTrue(runtime.drainedDiagnostics.contains(where: { $0.time == .milliseconds(2_800) }))
            XCTAssertTrue(runtime.drainedDiagnostics.allSatisfy { $0.time <= .seconds(3) })
            XCTAssertEqual(emitted.count, 1)
            for line in emitted {
                XCTAssertFalse(String(decoding: line, as: UTF8.self).contains("busy"))
            }
            XCTAssertTrue(runtime.terminated)
            XCTAssertFalse(runtime.closedCleanly)
        }

        // Case B: Partial writes (chunks every 0.5 s) reset the 3.0 s stall deadline across > 4.0 s total time.
        do {
            let runtime = VirtualEngineRuntime()
            runtime.writablePolicy = .chunked(chunkSize: 65_536, interval: .milliseconds(500))
            runtime.scheduleInput(at: .zero, data: largePayload)
            runtime.scheduleInput(at: .zero, data: Data())
            runtime.exitAfterEOF = .milliseconds(10)
            var receivedLargeLength = 0
            runtime.onCommandReceived = { line, rt in
                let frame = try? JSONSerialization.jsonObject(with: line) as? [String: Any]
                switch frame?["method"] as? String {
                case "hello":
                    rt.scheduleOutput(
                        at: rt.currentTime,
                        data: Data(#"{"id":17,"result":{"major":1,"capabilities":[]}}"#.utf8) + Data([10])
                    )
                case "future":
                    receivedLargeLength = (frame?["text"] as? String)?.count ?? 0
                    rt.scheduleOutput(
                        at: rt.currentTime + .milliseconds(100),
                        data: Data(#"{"id":72,"error":{"code":"unknown_method"}}"#.utf8) + Data([10])
                    )
                case "shutdown":
                    rt.scheduleOutput(
                        at: rt.currentTime + .milliseconds(10),
                        data: Data(#"{"id":23,"result":true}"#.utf8) + Data([10])
                    )
                    rt.scheduleOutput(at: rt.currentTime + .milliseconds(10), data: Data())
                default:
                    break
                }
            }
            var replies = [NSDictionary]()
            try MediaClient(root: root).run(using: runtime) { line in
                replies.append(try JSONSerialization.jsonObject(with: line) as! NSDictionary)
            }
            XCTAssertEqual(receivedLargeLength, 524_288)
            XCTAssertGreaterThan(runtime.currentTime, .seconds(4))
            XCTAssertGreaterThanOrEqual(runtime.partialWriteCount, 9)
            XCTAssertEqual(replies.count, 3)
            if replies.count == 3 {
                XCTAssertEqual(replies[0]["id"] as? Int, 17)
                XCTAssertEqual(replies[1], ["id": 72, "error": ["code": "unknown_method"]] as NSDictionary)
                XCTAssertEqual(replies[2], ["id": 23, "result": true] as NSDictionary)
            }
            XCTAssertTrue(runtime.closedCleanly)
            XCTAssertFalse(runtime.terminated)
        }
    }
}

private final class VirtualEngineRuntime: EngineRuntime {
    enum WritablePolicy {
        case immediate
        case stalled(eagainAt: [Duration])
        case chunked(chunkSize: Int, interval: Duration)
    }

    var currentTime: Duration = .zero
    var writablePolicy: WritablePolicy = .immediate {
        didSet {
            if case .stalled(let times) = writablePolicy {
                pendingEagainTimes = times.sorted()
            } else {
                pendingEagainTimes = []
            }
            nextWritableAt = nil
        }
    }
    var exitAfterEOF: Duration? = .zero
    var exitStatus: Int32 = 0
    var onCommandReceived: ((Data, VirtualEngineRuntime) -> Void)?

    private(set) var drainedDiagnostics: [(time: Duration, data: Data)] = []
    private(set) var exitWaitTimeouts: [Duration] = []
    private(set) var eagainCount = 0
    private(set) var partialWriteCount = 0
    private(set) var terminated = false
    private(set) var closedCleanly = false

    private var outputEvents: [(at: Duration, data: Data)] = []
    private var diagnosticsEvents: [(at: Duration, data: Data)] = []
    private var inputEvents: [(at: Duration, data: Data)] = []
    private var pendingEagainTimes: [Duration] = []
    private var nextWritableAt: Duration?
    private var stdinBuffer = Data()

    func scheduleOutput(at time: Duration, data: Data) {
        insert((time, data), into: &outputEvents)
    }

    func scheduleDiagnostics(at time: Duration, data: Data) {
        insert((time, data), into: &diagnosticsEvents)
    }

    func scheduleInput(at time: Duration, data: Data) {
        insert((time, data), into: &inputEvents)
    }

    private func insert(_ event: (at: Duration, data: Data), into list: inout [(at: Duration, data: Data)]) {
        if let index = list.firstIndex(where: { $0.at > event.at }) {
            list.insert(event, at: index)
        } else {
            list.append(event)
        }
    }

    func now() -> Duration {
        currentTime
    }

    func writeInitial(_ data: Data) throws {
        consumeEngineStdin(data)
    }

    func poll(watching: EnginePollChannels, timeoutMilliseconds: Int32) -> EnginePollOutcome {
        var candidates: [(at: Duration, channel: EnginePollChannels)] = []
        if watching.contains(.output), let next = outputEvents.first {
            candidates.append((max(currentTime, next.at), .output))
        }
        if watching.contains(.diagnostics), let next = diagnosticsEvents.first {
            candidates.append((max(currentTime, next.at), .diagnostics))
        }
        if watching.contains(.input), let next = inputEvents.first {
            candidates.append((max(currentTime, next.at), .input))
        }
        if watching.contains(.writable) {
            switch writablePolicy {
            case .immediate:
                candidates.append((currentTime, .writable))
            case .stalled:
                if let next = pendingEagainTimes.first {
                    candidates.append((max(currentTime, next), .writable))
                }
            case .chunked(_, let interval):
                let target = nextWritableAt ?? (currentTime + interval)
                nextWritableAt = target
                candidates.append((max(currentTime, target), .writable))
            }
        }

        let pollDeadline: Duration? = timeoutMilliseconds >= 0
            ? currentTime + .milliseconds(Int64(timeoutMilliseconds))
            : nil
        let earliest = candidates.map(\.at).min()

        if let earliest, pollDeadline == nil || earliest <= pollDeadline! {
            currentTime = earliest
            var ready: EnginePollChannels = []
            for candidate in candidates where candidate.at == earliest {
                ready.insert(candidate.channel)
            }
            return .ready(ready)
        }

        if let pollDeadline {
            currentTime = pollDeadline
            return .timedOut
        }
        return .failed
    }

    func readDiagnostics() -> Data {
        let event = diagnosticsEvents.removeFirst()
        drainedDiagnostics.append((currentTime, event.data))
        return event.data
    }

    func readOutput() -> Data {
        outputEvents.removeFirst().data
    }

    func writePending(_ data: Data) -> EngineWriteOutcome {
        switch writablePolicy {
        case .immediate:
            consumeEngineStdin(data)
            return .wrote(data.count)
        case .stalled:
            if !pendingEagainTimes.isEmpty {
                pendingEagainTimes.removeFirst()
            }
            eagainCount += 1
            return .wouldBlock
        case .chunked(let chunkSize, let interval):
            let count = min(chunkSize, data.count)
            partialWriteCount += 1
            consumeEngineStdin(Data(data.prefix(count)))
            nextWritableAt = count < data.count ? currentTime + interval : nil
            return .wrote(count)
        }
    }

    func readInput() -> EngineReadOutcome {
        .data(inputEvents.removeFirst().data)
    }

    func waitForExit(timeout: Duration) -> Int32? {
        exitWaitTimeouts.append(timeout)
        if let delay = exitAfterEOF, delay <= timeout {
            currentTime += delay
            return exitStatus
        }
        currentTime += timeout
        return nil
    }

    func close(cleanExit: Bool) {
        if cleanExit {
            closedCleanly = true
        } else {
            terminated = true
        }
    }

    private func consumeEngineStdin(_ chunk: Data) {
        stdinBuffer.append(chunk)
        while let newline = stdinBuffer.firstIndex(of: 10) {
            let line = Data(stdinBuffer[..<newline])
            stdinBuffer.removeSubrange(...newline)
            onCommandReceived?(line, self)
        }
    }
}

extension MediaClientTests {
    func testInvalidShutdownIsRejectedAndSessionContinues() throws {
        let commands = [
            #"{"id":-1,"method":"shutdown"}"#,
            #"{"id":3.0,"method":"shutdown"}"#,
            #"{"id":42,"method":"shutdown","params":null}"#,
            #"{"method":"shutdown"}"#,
            #"{"id":43,"method":"hello","params":{"major":1}}"#,
            #"{"id":44,"method":"shutdown"}"#
        ]
        let pipe = Pipe()
        try pipe.fileHandleForWriting.write(contentsOf: Data((commands.joined(separator: "\n") + "\n").utf8))
        var replies = [NSDictionary]()
        try MediaClient(root: root).run(input: pipe.fileHandleForReading) { line in
            replies.append(try JSONSerialization.jsonObject(with: line) as! NSDictionary)
        }
        guard replies.count == 7 else { return XCTFail("Missing replies") }
        for (index, id) in ([NSNull(), NSNull(), 42, NSNull()] as [Any]).enumerated() {
            XCTAssertEqual(replies[index + 1], ["id": id, "error": ["code": "invalid_request"]] as NSDictionary)
        }
        XCTAssertEqual(replies[5]["id"] as? Int, 43)
        XCTAssertEqual((replies[5]["result"] as? NSDictionary)?["major"] as? Int, 1)
        XCTAssertEqual(replies[6], ["id": 44, "result": true] as NSDictionary)
    }

    func testFinalRequestWithoutNewline() throws {
        let pipe = Pipe()
        try pipe.fileHandleForWriting.write(contentsOf: Data(#"{"id":72,"method":"shutdown"}"#.utf8))
        try pipe.fileHandleForWriting.close()
        var ids = [Int]()
        try MediaClient(root: root).run(input: pipe.fileHandleForReading) { line in
            let message = try JSONSerialization.jsonObject(with: line) as! NSDictionary
            ids.append(message["id"] as! Int)
        }
        XCTAssertEqual(ids, [17, 72])
    }
}

extension MediaClientTests {
    func testParseEventsAndSelection() throws {
        let data = try Data(contentsOf: root.appendingPathComponent("macos/tests/media_protocol.json"))
        struct Sample: Decodable {
            let reply: ParseEvent
            let events: [ParseEvent]
        }
        struct Samples: Decodable { let parse: Sample }
        let sample = try JSONDecoder().decode(Samples.self, from: data).parse
        guard case .accepted(id: 101) = sample.reply,
              sample.events.count == 2,
              case .item(id: 101, let item) = sample.events[0],
              case .finished(id: 101, count: 1, code: nil) = sample.events[1]
        else { return XCTFail("Unexpected parse sequence") }
        XCTAssertEqual(item.title, "Clip")
        let format = try XCTUnwrap(item.formats.first)
        XCTAssertEqual(format.label, "MP4")
        let selection = try XCTUnwrap(item.select(formatId: format.formatId))
        XCTAssertEqual(selection.resultId, "r1")
        XCTAssertEqual(selection.formatId, "f1")
        XCTAssertNil(item.select(formatId: "expired"))
    }
}

extension MediaClientTests {
    func testDownloadFromSelection() throws {
        let data = try Data(contentsOf: root.appendingPathComponent("macos/tests/media_protocol.json"))
        let samples = try JSONSerialization.jsonObject(with: data) as! [String: [String: Any]]
        let items = try XCTUnwrap(samples["parse"]?["events"] as? [NSDictionary])
        let event = try JSONDecoder().decode(ParseEvent.self, from: JSONSerialization.data(withJSONObject: items[0]))
        guard case .item(_, let item) = event else { return XCTFail("Expected an item") }
        let selection = try XCTUnwrap(item.select(formatId: "f1"))
        let request = try selection.downloadRequest(id: 102, directory: URL(fileURLWithPath: "/tmp/media"))
        XCTAssertEqual(try JSONSerialization.jsonObject(with: request) as? NSDictionary,
                       samples["download"]?["request"] as? NSDictionary)
    }

    func testVerifiedProtocolSampleMatchesClientContract() throws {
        let data = try Data(contentsOf: root.appendingPathComponent("macos/tests/media_protocol.json"))
        let samples = try JSONSerialization.jsonObject(with: data) as! [String: [String: Any]]
        let hello = try XCTUnwrap((samples["hello"]?["reply"] as? [String: Any])?["result"] as? [String: Any])
        let capabilities = try XCTUnwrap(hello["capabilities"] as? [String])
        XCTAssertTrue(capabilities.contains("resolve"))
        XCTAssertTrue(capabilities.contains("cover"))
        XCTAssertNotNil(samples["resolve"]?["request"])
        XCTAssertNotNil(samples["cover"]?["events"])

        let items = try XCTUnwrap(samples["parse"]?["events"] as? [NSDictionary])
        let parsed = try JSONDecoder().decode(ParseEvent.self, from: JSONSerialization.data(withJSONObject: items[0]))
        guard case .item(_, let item) = parsed else { return XCTFail("Expected an item") }
        let selection = try XCTUnwrap(item.select(formatId: "f1"))
        let verifiedRequest = try selection.downloadRequest(
            id: 112, directory: URL(fileURLWithPath: "/tmp/media"),
            expectedDirectory: (device: 16777234, inode: 42))
        XCTAssertEqual(try JSONSerialization.jsonObject(with: verifiedRequest) as? NSDictionary,
                       samples["downloadVerified"]?["request"] as? NSDictionary)

        struct Sample: Decodable {
            let reply: DownloadEvent
            let events: [DownloadEvent]
        }
        struct Container: Decodable { let downloadVerified: Sample }
        let sample = try JSONDecoder().decode(Container.self, from: data).downloadVerified
        guard case .accepted(id: 112, taskId: "t3") = sample.reply,
              sample.events.count == 2,
              case .progress("t3", 0.5, nil, nil) = sample.events[0],
              case .deliveredWithGaps("t3", "/tmp/media/clip.mp4", 1, 1.25) = sample.events[1]
        else { return XCTFail("Unexpected downloadVerified sequence") }
    }
}

extension MediaClientTests {
    func testDownloadSequence() throws {
        let data = try Data(contentsOf: root.appendingPathComponent("macos/tests/media_protocol.json"))
        struct Sample: Decodable {
            let reply: DownloadEvent
            let events: [DownloadEvent]
        }
        struct Samples: Decodable { let download: Sample }
        let sample = try JSONDecoder().decode(Samples.self, from: data).download
        guard case .accepted(id: 102, taskId: "t1") = sample.reply,
              sample.events.count == 2,
              case .progress("t1", 0.5, nil, nil) = sample.events[0],
              case .delivered("t1", "/tmp/media/clip.mp4") = sample.events[1]
        else { return XCTFail("Unexpected download sequence") }
    }
}

extension MediaClientTests {
    func testMissingToolDetails() throws {
        for tool in ["ffmpeg", "ffprobe"] {
            let line = #"{"id":8,"error":{"code":"missing_tool","tool":"\#(tool)"}}"#
            let reply = try JSONDecoder().decode(DownloadEvent.self, from: Data(line.utf8))
            guard case .missingTool(8, let name) = reply else { return XCTFail("Discarded the tool name") }
            XCTAssertEqual(name, tool)
        }
    }
}

extension MediaClientTests {
    func testIncompleteDelivery() throws {
        let prefix = #"{"event":"task","status":"delivered","taskId":"t1","path":"/tmp/clip.mp4","#
        func event(_ fields: String) throws -> DownloadEvent {
            try JSONDecoder().decode(DownloadEvent.self, from: Data((prefix + fields + "}").utf8))
        }
        for duration: Double? in [nil, 1.25] {
            let fields = #""missingFragments":2"# + (duration.map { #","missingSeconds":\#($0)"# } ?? "")
            guard case .deliveredWithGaps("t1", "/tmp/clip.mp4", 2, let seconds) = try event(fields) else {
                return XCTFail("Missing fragments must remain visible")
            }
            XCTAssertEqual(seconds, duration)
        }
        XCTAssertThrowsError(try event(#""missingFragments":0"#))
        XCTAssertThrowsError(try event(#""missingFragments":1,"missingSeconds":-1"#))
        XCTAssertThrowsError(try event(#""missingSeconds":3"#))
    }
}

extension MediaClientTests {
    func testPausedMustBeNegotiatedAndAdvanceVersion() throws {
        for negotiated in [false, true] {
            let folder = try fixture("""
            import json
            input()
            print('{"id":17,"result":{"major":1,"capabilities":["jobsV1"],"credentials":false}}', flush=True)
            if \(negotiated ? "True" : "False"):
                input()
                print('{"id":18,"result":{"version":1,"naming":"quality"}}', flush=True)
            input()
            print('{"id":99,"result":{"taskId":"a","jobId":"b","version":1}}')
            for version in (1, 2):
                print(json.dumps(dict(event="task", status="paused", taskId="a", jobId="b", version=version)), flush=True)
            input()
            print('{"id":23,"result":true}')
            """)
            let pipe = Pipe()
            if negotiated {
                try pipe.fileHandleForWriting.write(contentsOf: Data("{\"id\":18,\"method\":\"openLibrary\"}\n".utf8))
            }
            try pipe.fileHandleForWriting.write(contentsOf: Data("{\"id\":99,\"method\":\"download\"}\n".utf8))
            try pipe.fileHandleForWriting.close()
            var versions = [Int]()
            func run() throws {
                try MediaClient(root: folder, library: folder.appendingPathComponent("library"))
                    .run(input: pipe.fileHandleForReading) { data in
                        let frame = try JSONSerialization.jsonObject(with: data) as? [String: Any]
                        if let version = frame?["version"] as? Int { versions.append(version) }
                    }
            }
            if negotiated { try run() } else { XCTAssertThrowsError(try run()) }
            XCTAssertEqual(versions, negotiated ? [2] : [])
        }
    }
}

extension MediaClientTests {
    func testSharedJobProtocolAcrossTwoAttemptsAndHistory() throws {
        let data = try Data(contentsOf: root.appendingPathComponent("macos/tests/media_protocol.json"))
        let samples = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: [String: Any]])
        let names = ["jobsHello", "openLibrary", "admitJob", "pauseJob", "jobs", "continueJob", "history", "shutdown"]
        let folder = try fixture("""
        import json
        with open("media_protocol.json") as file:
            examples = json.load(file)
        for key in \(names):
            example = examples[key]
            assert json.loads(input()) == example['request']
            print(json.dumps(example['reply']), flush=True)
            for event in example.get('events', []):
                print(json.dumps(event), flush=True)
        """)
        try data.write(to: folder.appendingPathComponent("media_protocol.json"))
        let pipe = Pipe()
        for name in names.dropFirst().dropLast() {
            let command = try XCTUnwrap(samples[name]?["request"] as? NSDictionary, name)
            try pipe.fileHandleForWriting.write(contentsOf: JSONSerialization.data(withJSONObject: command) + [10])
        }
        try pipe.fileHandleForWriting.close()
        var ids = [Int]()
        var attempts = [JobAttempt]()
        var events = [DownloadEvent]()
        try MediaClient(root: folder, library: folder.appendingPathComponent("library"))
            .run(input: pipe.fileHandleForReading) { line in
                let frame = try XCTUnwrap(JSONSerialization.jsonObject(with: line) as? [String: Any])
                if let id = frame["id"] as? Int {
                    ids.append(id)
                    if let reply = try? JSONDecoder().decode(JobAttempt.Reply.self, from: line) {
                        attempts.append(reply.result)
                    }
                } else {
                    events.append(try JSONDecoder().decode(DownloadEvent.self, from: line))
                }
            }
        XCTAssertEqual(ids, [17, 18, 201, 202, 203, 204, 205, 23])
        XCTAssertEqual(attempts.map(\.jobId), ["j1", "j1"])
        XCTAssertEqual(attempts.map(\.taskId), ["a1", "a2"])
        XCTAssertEqual(attempts.map(\.version), [1, 3])
        guard events.count == 3, case .progress("a1", 0.5, nil, nil) = events[0],
              case .paused("a1") = events[1], case .delivered("a2", "/tmp/media/clip.mp4") = events[2] else {
            return XCTFail("Expected progress, confirmed pause and delivery")
        }
    }
}
