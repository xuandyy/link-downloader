import XCTest
import LiveSession

// Same operations as the window, with real Swift/Python pipes and disposable
// HTTP sources. Only the external site and system proxy settings are replaced.
final class WindowIntegrationTests: XCTestCase {
    let root = (0..<5).reduce(URL(fileURLWithPath: #filePath)) { url, _ in url.deletingLastPathComponent() }
    let work = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    let control = Pipe()
    var port = 0
    var samples: URL { work.appendingPathComponent("samples") }

    @MainActor
    func waitFor(file: StaticString = #filePath, line: UInt = #line, _ condition: () -> Bool) async throws {
        let end = ContinuousClock.now + .seconds(15)
        while !condition() {
            guard ContinuousClock.now < end else {
                XCTFail("Expected window state was not reached", file: file, line: line)
                throw CancellationError()
            }
            try await Task.sleep(for: .milliseconds(20))
        }
    }

    @MainActor
    func launch() async throws -> WindowSession {
        let fm = FileManager.default
        try fm.createDirectory(at: work, withIntermediateDirectories: true)
        let home = work
        addTeardownBlock { try fm.removeItem(at: home) }
        let server = Process()
        server.executableURL = root.appendingPathComponent(".venv-macos/bin/python")
        server.arguments = ["-I", "-B", root.appendingPathComponent("macos/window_samples.py").path, work.path]
        server.standardInput = control
        server.environment = ["HOME": work.path, "TMPDIR": work.path, "NO_PROXY": "*"]
        try server.run()
        let handle = control.fileHandleForWriting
        addTeardownBlock {
            try handle.close()
            server.waitUntilExit()
            XCTAssertEqual(server.terminationStatus, 0)
        }
        let file = work.appendingPathComponent("port")
        try await waitFor { fm.fileExists(atPath: file.path) || !server.isRunning }
        port = try XCTUnwrap(Int(String(contentsOf: file, encoding: .utf8)))
        let session = WindowSession(root: work.appendingPathComponent("engine"), downloadsFolder: work)
        addTeardownBlock {
            await withCheckedContinuation { continuation in
                Task { @MainActor in session.shutdown { continuation.resume() } }
            }
        }
        session.start()
        try await waitFor { session.ready }
        return session
    }

    @MainActor
    func parse(_ path: String, in session: WindowSession) async throws -> ResultCard {
        session.input = "分享 http://127.0.0.1:\(port)/\(path)"
        session.parse()
        try await waitFor { !session.parsing }
        return try XCTUnwrap(session.cards.first, session.notice)
    }

    @MainActor
    func testRealSelectionAndPublication() async throws {
        let s = try await launch()
        let first = try await parse("multi.html", in: s)
        XCTAssertEqual(s.cards.count, 2)
        XCTAssertEqual(first.formatID, first.item.formats.first?.formatId)
        s.download(first)
        try await waitFor { s.activeCount == 0 }
        let task = try XCTUnwrap(s.tasks.first)
        XCTAssertEqual(task.status, .delivered, task.message)
        let actual = URL(fileURLWithPath: try XCTUnwrap(task.path))
        XCTAssertEqual(actual.deletingLastPathComponent().path, s.directory.path)
        XCTAssertEqual(try Data(contentsOf: actual), try Data(contentsOf: samples.appendingPathComponent("clip.mp4")))
        try FileManager.default.moveItem(at: actual, to: work.appendingPathComponent("moved.mp4"))
        s.open(task)
        XCTAssertFalse(s.notice.isEmpty)
    }
}
