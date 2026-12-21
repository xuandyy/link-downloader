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

extension WindowSessionTests {
    func testFirstEpisodeIsSameWorkWhenDeduplicating() {
        let base = "https://www.bilibili.com/video/BV1444444444"
        XCTAssertEqual(videoURL(base + "/"), videoURL(base + "?p=1"))
        XCTAssertNotEqual(videoURL(base), videoURL(base + "/?p=2"))
    }

    private var singleVideo: String {
        """
        name = p['url'].split('/')[-1]
        send(id=id, event='item', title=name, resultId=f'r{id}', needsEpisode=name=='episodes',
             formats=[dict(formatId=f, label=f) for f in ('v','a')])
        send(id=id, event='parse_end', count=1)
        continue
        """
    }

    @MainActor
    func testVideoBatchRetriesOnlyRejectedAndProtectsUnknownAfterClear() async throws {
        let s = try await session("""
        if number <= 2:
            send(id=id, error=dict(code='busy' if number==1 else 'unknown_outcome'))
        else:
            send(id=id, result=dict(taskId=tid))
            send(event='task', taskId=tid, status='delivered', path='/sample.mp4')
        """, parseCommands: singleVideo)
        choose(["rejected", "BV1444444444?p=2", "episodes"], in: s)
        s.joinVideos(download: true)
        try await waitFor { !s.parsing && s.activeCount == 0 }
        let rows = try XCTUnwrap(s.videoBatch?.rows)
        XCTAssertEqual(rows.map(\.canRetry), [true, false, false])
        XCTAssertTrue(rows[1].status.contains("待核对"))
        XCTAssertTrue(rows[2].status.contains("确认"))
        s.retryVideo(rows[1])
        s.retryVideo(rows[0])
        s.retryVideo(rows[0])
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(s.tasks.map(\.status), [.delivered, .unknown, .failed])
        XCTAssertTrue(s.videoBatch?.rows[0].status.contains("已加入") == true)
        s.clear()
        choose(["rejected/", "BV1444444444/?p=2", "BV1444444444/?p=3"], in: s)
        s.joinVideos(download: true)
        try await waitFor { !s.parsing && s.activeCount == 0 }
        XCTAssertEqual(s.cards.map(\.source), ["https://www.bilibili.com/video/BV1444444444/?p=3"])
        XCTAssertEqual(s.tasks.count, 4)
    }

    @MainActor
    func testVideoBatchWaitsAt32AndResumesAfterCancel() async throws {
        let s = try await session("""
        if method == 'download':
            active.add(tid)
            send(id=id, result=dict(taskId=tid))
        elif method == 'cancel':
            active.remove(p['taskId'])
            send(id=id, result=dict(accepted=True))
            send(event='task', taskId=p['taskId'], status='cancelled')
        """, parseCommands: singleVideo)
        choose((1...31).map(String.init), in: s)
        s.joinVideos(download: true)
        try await waitFor { !s.parsing && s.tasks.first?.canCancel == true }
        choose(["next", "later"], in: s)
        s.joinVideos(download: true)
        try await waitFor { !s.parsing && s.tasks.first?.canCancel == true }
        XCTAssertEqual(s.activeCount, 32)
        XCTAssertEqual(s.cards.count, 32)
        XCTAssertEqual(s.videoBatch?.canResume, true)
        s.cancel(try XCTUnwrap(s.tasks.last))
        try await waitFor { s.activeCount == 31 }
        s.resumeVideoBatch()
        try await waitFor { !s.parsing }
        XCTAssertEqual(s.activeCount, 32)
        XCTAssertEqual(s.tasks.first?.title, "later")
    }
}

extension WindowSessionTests {
    @MainActor
    func testVideoBatchStopsBeforeNextParseIfAuthorizationExpiresOnSubmit() async throws {
        let s = try await session("send(id=id, error=dict(code='access_expired'))", parseCommands: singleVideo)
        choose(["first", "later"], in: s)
        s.joinVideos(download: true)
        try await waitFor { !s.parsing && s.activeCount == 0 }
        XCTAssertNil(s.videoList)
        XCTAssertNil(s.videoBatch)
        XCTAssertEqual(s.cards.map(\.item.title), ["first"])
        XCTAssertEqual(s.tasks.count, 1)
    }

    @MainActor
    func testVideoBatchProtectsPendingAfterClearAndHonorsConfirmedDirectory() async throws {
        let s = try await session("""
        send(id=id, result=dict(taskId=tid))
        send(event='task', taskId=tid, status='delivered', path='/sample.mp4')
        """, parseCommands: singleVideo)
        let original = s.directory
        choose(["first", "later"], in: s)
        s.joinVideos(download: true)
        s.changeDirectory(original.deletingLastPathComponent())
        try await waitFor { !s.parsing }
        XCTAssertTrue(s.tasks.isEmpty)
        XCTAssertEqual(s.videoBatch?.canResume, true)
        s.changeDirectory(original)
        s.onDownloadStatus = { [weak s] _, status in
            guard let s, status == .submitting else { return }
            s.clear()
            self.choose(["later/"], in: s)
            s.joinVideos(download: true)
            XCTAssertNil(s.videoBatch)
        }
        s.resumeVideoBatch()
        try await waitFor { s.tasks.first?.status == .delivered }
        XCTAssertTrue(s.cards.isEmpty)
        XCTAssertEqual(s.tasks.count, 1)
    }
}
