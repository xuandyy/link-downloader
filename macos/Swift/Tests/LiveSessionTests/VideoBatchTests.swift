import XCTest
@testable import LiveSession

extension WindowSessionTests {
    @MainActor
    private func choose(_ names: [String], in session: WindowSession) {
        var list = VideoList(url: "https://www.bilibili.com/list/ml123")
        list.entries = names.map { VideoEntry(url: "https://www.bilibili.com/video/\($0)", title: $0, invalid: false) }
        list.selected = Set(list.entries.map(\.url))
        session.videoList = list
    }

    @MainActor
    func testVideoBatchStopIgnoresLateResults() async throws {
        let s = try await session()
        choose(["first", "later"], in: s)
        s.joinVideos(download: false)
        s.stopVideoBatch()
        try await waitFor { !s.parsing }
        XCTAssertTrue(s.cards.isEmpty)
        XCTAssertTrue(s.tasks.isEmpty)
        s.resumeVideoBatch()
        try await waitFor { !s.parsing }
        XCTAssertEqual(s.cards.map(\.item.title), ["later0", "later1", "first0", "first1"])
        XCTAssertTrue(s.tasks.isEmpty)
    }
}

extension WindowSessionTests {
    @MainActor
    func testVideoBatchResumesOnlyAfterFreeingSlots() async throws {
        let s = try await session("send(id=id, result=dict(taskId=tid))", parseCommands: """
        count = 63 if p['url'].endswith('first') else 2
        if p['listLimit'] < count:
            send(id=id, event='parse_end', count=0, code='list_capacity')
        else:
            for k in range(count):
                send(id=id, event='item', title=str(k), resultId=f'r{id}-{k}', formats=[dict(formatId='v', label='v')])
            send(id=id, event='parse_end', count=count)
        continue
        """)
        choose(["first", "pair", "next"], in: s)
        s.joinVideos(download: false)
        try await waitFor { !s.parsing }
        XCTAssertEqual(s.cards.count, 63)
        XCTAssertEqual(s.videoBatch?.canResume, true)
        XCTAssertFalse(s.canReleaseVideos)
        s.download(try XCTUnwrap(s.cards.first))
        try await waitFor { s.canReleaseVideos }
        s.releaseProcessedVideos()
        s.resumeVideoBatch()
        try await waitFor { !s.parsing }
        XCTAssertEqual(s.cards.count, 64)
        XCTAssertFalse(s.cards.contains(where: \.expired))
        XCTAssertEqual(s.videoBatch?.canResume, true)
        XCTAssertEqual(s.videoBatch?.rows.last?.status, "待解析")
        XCTAssertEqual(s.tasks.count, 1)
    }

    @MainActor
    func testVideoBatchRetryOnlyFailedItem() async throws {
        let s = try await session()
        choose(["slow", "later"], in: s)
        s.joinVideos(download: false)
        try await waitFor { !s.parsing }
        let row = try XCTUnwrap(s.videoBatch?.rows.first)
        XCTAssertTrue(row.canRetry)
        XCTAssertEqual(s.cards.map(\.item.title), ["later0", "later1"])
        s.retryVideo(row)
        try await waitFor { !s.parsing }
        s.retryVideo(row)
        XCTAssertFalse(s.parsing)
        XCTAssertEqual(s.cards.map(\.item.title), ["slow0", "slow1", "later0", "later1"])
    }
}
