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

extension WindowSessionTests {
    @MainActor
    func testReparseOldCardsReusesCompleteReplacement() async throws {
        let s = try await session("""
        active.add(tid)
        send(id=id, result=dict(taskId=tid))
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        var stopped = false
        s.shutdown { stopped = true }
        try await waitFor { stopped }
        let old = s.cards
        s.start()
        try await waitFor { s.ready }
        s.reparse(try XCTUnwrap(old.first))
        try await waitFor { !s.parsing }
        let replacement = try XCTUnwrap(s.cards.first)
        s.select(replacement, formatID: "a")
        s.reparse(try XCTUnwrap(old.last))
        try await waitFor { !s.parsing }
        XCTAssertEqual(s.focusCard, replacement.id)
        XCTAssertEqual(s.cards.first?.formatID, "a")
        s.downloadAll()
        XCTAssertEqual(s.tasks.count, 2)
    }

    @MainActor
    func testReparseOldCardsRefreshesPartialGroupWithoutCancellingTask() async throws {
        let s = try await session("""
        if number == 1:
            active.add(tid)
            send(id=id, result=dict(taskId=tid))
        else:
            send(id=id, error=dict(code='invalid_selection'))
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        s.downloadAll()
        try await waitFor { s.batch?.rejected == 1 }
        let expired = try XCTUnwrap(s.cards.first(where: \.expired))
        let active = try XCTUnwrap(s.tasks.first(where: \.active))
        s.reparse(expired)
        try await waitFor { !s.parsing }
        XCTAssertEqual(s.cards.filter { !$0.expired }.map(\.item.title), ["A0", "A1"])
        XCTAssertTrue(s.cards.suffix(2).allSatisfy(\.expired))
        s.clear()
        XCTAssertEqual(s.tasks.filter(\.active).map(\.id), [active.id])
    }
}

extension WindowSessionTests {
    @MainActor
    func testSecondBatchTapPreservesFirstPendingResults() async throws {
        let s = try await session("""
        if number == 1:
            active.add(tid)
            send(id=id, result=dict(taskId=tid))
        else:
            send(id=id, error=dict(code='busy'))
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        // No main-actor suspension between taps, so both requests still await replies.
        s.downloadAll()
        s.downloadAll()
        try await waitFor { !s.tasks.contains(where: { $0.status == .submitting }) }
        XCTAssertEqual(s.tasks.count, 2)
        XCTAssertEqual(s.batch?.accepted, 1)
        XCTAssertEqual(s.batch?.rejected, 1)
        XCTAssertEqual(s.batch?.skipped, 0)
        s.downloadAll()
        XCTAssertEqual(s.batch?.skipped, 2)
        XCTAssertEqual(s.tasks.count, 2)
    }
}

extension WindowSessionTests {
    @MainActor
    func testProxyFailureSuggestsCheckingBothProxyAndNetwork() async throws {
        let s = try await session("""
        send(id=id, result=dict(taskId=tid))
        send(event='task', taskId=tid, status='failed', code='proxy_failed')
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        s.download(try XCTUnwrap(s.cards.first))
        try await waitFor { s.activeCount == 0 }
        let message = try XCTUnwrap(s.tasks.first?.message)
        XCTAssertTrue(message.contains("代理"))
        XCTAssertTrue(message.contains("网络"))
    }
}
