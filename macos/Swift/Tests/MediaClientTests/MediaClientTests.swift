import XCTest
import MediaClient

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
        let folder = try fixture("""
        import time
        input()
        time.sleep(11)
        print('{"id":17,"result":{"major":1,"capabilities":[]}}', flush=True)
        input()
        print('{"id":23,"result":true}')
        """)
        let pipe = Pipe()
        try pipe.fileHandleForWriting.close()
        var ids = [Int]()
        try MediaClient(root: folder).run(input: pipe.fileHandleForReading) { line in
            let reply = try JSONSerialization.jsonObject(with: line) as! NSDictionary
            ids.append(reply["id"] as! Int)
        }
        XCTAssertEqual(ids, [17, 23])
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
        let folder = try fixture("""
        import os, time
        input()
        print('{"id":17,"result":{"major":1,"capabilities":[]}}', flush=True)
        input()
        print('{"id":23,"result":true}', flush=True)
        os.close(1)
        time.sleep(4)
        """)
        let pipe = Pipe()
        try pipe.fileHandleForWriting.close()
        XCTAssertThrowsError(try MediaClient(root: folder).run(input: pipe.fileHandleForReading) { _ in })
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
