import XCTest
import LiveSession

extension WindowSessionTests {
    @MainActor
    func testRetryRequiresExplicitChoiceForReplacedDirectory() async throws {
        let s = try await session("""
        send(id=id, result=dict(taskId=tid))
        if number > 1:
            pathlib.Path(p['directory'], 'written').touch()
        send(event='task', taskId=tid, status='failed', code='network_failed')
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        s.download(try XCTUnwrap(s.cards.first))
        try await waitFor { s.activeCount == 0 }
        let failed = try XCTUnwrap(s.tasks.first)
        let url = failed.directory
        let fm = FileManager.default
        try fm.moveItem(at: url, to: url.deletingLastPathComponent().appendingPathComponent("original"))
        try fm.createDirectory(at: url, withIntermediateDirectories: false)
        let before = s.notice
        s.retry(failed)
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(s.tasks.count, 1)
        XCTAssertNotEqual(s.notice, before)
        XCTAssertTrue(try fm.contentsOfDirectory(atPath: url.path).isEmpty)
        s.retry(failed, directory: url)
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(s.tasks.count, 2)
        XCTAssertTrue(fm.fileExists(atPath: url.appendingPathComponent("written").path))
    }
}
