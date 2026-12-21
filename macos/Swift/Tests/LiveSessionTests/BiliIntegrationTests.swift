import XCTest
@testable import LiveSession

extension WindowIntegrationTests {
    @MainActor
    private func launchFavorites() async throws -> WindowSession {
        let initial = try await launch(persistent: true)
        await withCheckedContinuation { continuation in initial.shutdown { continuation.resume() } }
        let wrapper = work.appendingPathComponent("engine/macos/engine/media_engine.py")
        let code = try String(contentsOf: wrapper, encoding: .utf8)
        let setup = """
        from macos.tests.bili_samples import install
        install(Path.cwd().parent)
        media_engine.main()
        """
        try code.replacingOccurrences(of: "media_engine.main()", with: setup)
            .write(to: wrapper, atomically: true, encoding: .utf8)
        return try await connect(persistent: true)
    }

    private func biliRequests() throws -> [String] {
        try String(contentsOf: work.appendingPathComponent("bili.trace"), encoding: .utf8)
            .split(separator: "\n").map(String.init)
    }

    @MainActor
    func testFavoriteSelectionToManualDownloadAndHistory() async throws {
        let session = try await launchFavorites()
        session.input = "分享我的收藏夹 https://www.bilibili.com/list/ml123 试试看"
        session.parse()
        try await waitFor { !session.parsing && session.videoList?.loading != true }
        let list = try XCTUnwrap(session.videoList, session.notice)
        XCTAssertTrue(list.presented)
        XCTAssertEqual(list.entries.map(\.title), ["未选作品", "失效作品", "选中作品"], list.message)
        XCTAssertTrue(session.cards.isEmpty)
        XCTAssertTrue(list.selected.isEmpty)
        let invalid = try XCTUnwrap(list.entries.first(where: \.invalid))
        session.toggleVideo(invalid)
        XCTAssertTrue(session.videoList?.selected.isEmpty == true)

        let choice = try XCTUnwrap(list.entries.last)
        XCTAssertEqual(choice.url, "https://www.bilibili.com/video/BV1444444444/")
        session.toggleVideo(choice)
        session.closeVideos()
        XCTAssertEqual(session.videoList?.presented, false)
        session.showVideos()
        XCTAssertEqual(session.videoList?.presented, true)
        XCTAssertEqual(session.videoList?.selected, [choice.url])
        XCTAssertEqual(try Set(biliRequests()), ["favorites"])

        session.joinVideos(download: false)
        try await waitFor { !session.parsing && !session.cards.isEmpty }
        XCTAssertTrue(session.tasks.isEmpty)
        let card = try XCTUnwrap(session.cards.first, session.notice)
        XCTAssertEqual(session.cards.count, 1)
        XCTAssertEqual(card.item.platform, "B站")
        XCTAssertTrue(card.item.title.contains("BV1444444444"))
        let small = try XCTUnwrap(card.item.formats.first { $0.label.contains("320x180") })
        XCTAssertNotEqual(card.formatID, small.formatId)
        session.select(card, formatID: small.formatId)
        session.download(try XCTUnwrap(session.cards.first))
        session.clear()
        XCTAssertNil(session.videoList)
        XCTAssertTrue(session.cards.isEmpty)

        try await waitFor { session.activeCount == 0 }
        let task = try XCTUnwrap(session.tasks.first, session.notice)
        XCTAssertEqual(session.tasks.count, 1)
        XCTAssertEqual(task.cardID, card.id)
        XCTAssertEqual(task.formatID, small.formatId)
        XCTAssertEqual(task.status, .delivered, task.message)
        let file = URL(fileURLWithPath: try XCTUnwrap(task.path))
        XCTAssertEqual(try Data(contentsOf: file), try Data(contentsOf: samples.appendingPathComponent("clip.mp4")))
        await withCheckedContinuation { done in session.shutdown { done.resume() } }
        let beforeRestart = try biliRequests()
        XCTAssertEqual(Set(beforeRestart), ["favorites", "BV1444444444", "quality BV1444444444"])

        let next = try await connect(persistent: true)
        XCTAssertNil(next.videoList)
        XCTAssertTrue(next.cards.isEmpty)
        next.refreshHistory()
        try await waitFor { !next.historyBusy }
        let record = try XCTUnwrap(next.history.first, next.historyError)
        XCTAssertEqual(next.history.map(\.jobID), [task.jobID])
        var shown: [URL] = []
        next.presentFile = { url, reveal in
            XCTAssertTrue(reveal)
            shown.append(url)
            return true
        }
        next.open(record, reveal: true)
        try await waitFor { next.checkingFiles.isEmpty }
        XCTAssertEqual(shown, [file])
        XCTAssertEqual(try biliRequests(), beforeRestart)
    }

    @MainActor
    func testOnlyTenChosenFavoritesAreParsedInListOrder() async throws {
        let session = try await launchFavorites()
        session.input = "https://www.bilibili.com/list/ml300"
        session.parse()
        try await waitFor { !session.parsing && session.videoList?.loading != true }
        let page = try XCTUnwrap(session.videoList, session.notice)
        XCTAssertEqual(page.entries.count, 20, page.message)
        let first = try XCTUnwrap(page.entries.first)
        let last = try XCTUnwrap(page.entries.last)
        session.toggleVideo(last)
        session.toggleVideo(first)
        XCTAssertEqual(session.videoList?.selected, [first.url, last.url])
        session.toggleVideo(last)

        session.readVideos(all: true)
        try await waitFor { session.videoList?.loading == false }
        let list = try XCTUnwrap(session.videoList)
        XCTAssertEqual(list.entries.count, 300, list.message)
        session.toggleVideo(try XCTUnwrap(list.entries.last))
        let endpoints = try XCTUnwrap(session.videoList?.selected)
        XCTAssertEqual(endpoints.count, 2)
        session.selectVideos(.all, matching: "精选")
        XCTAssertEqual(session.videoList?.selected.count, 10)
        session.selectVideos(.none, matching: "精选")
        XCTAssertEqual(session.videoList?.selected, endpoints)
        session.selectVideos(.invert, matching: "精选")
        let ids = [1, 30, 60, 90, 120, 150, 180, 210, 240, 300].map { String(format: "BV1%09d", $0) }
        let urls = ids.map { "https://www.bilibili.com/video/\($0)/" }
        XCTAssertEqual(session.videoList?.orderedSelection.map(\.url), urls)
        XCTAssertEqual(try Set(biliRequests()), ["favorites"])

        let failure = work.appendingPathComponent("reject-" + ids[4])
        try Data().write(to: failure)
        session.joinVideos(download: false)
        try await waitFor { session.videoBatch?.running == false }
        XCTAssertTrue(session.tasks.isEmpty)
        XCTAssertEqual(session.cards.count, 9)
        let requests = try biliRequests()
        XCTAssertEqual(requests.filter { $0.hasPrefix("BV") }, ids)
        XCTAssertEqual(requests.filter { $0.hasPrefix("quality ") },
                       ids.filter { $0 != ids[4] }.map { "quality " + $0 })

        let failed = try XCTUnwrap(session.videoBatch?.rows.first(where: \.canRetry))
        XCTAssertEqual(failed.entry.url, urls[4])
        try FileManager.default.removeItem(at: failure)
        session.retryVideo(failed)
        try await waitFor { session.videoBatch?.running == false }
        XCTAssertEqual(Array(try biliRequests().dropFirst(requests.count)), [ids[4], "quality " + ids[4]])
        XCTAssertEqual(Set(session.cards.map(\.source)), Set(urls))
        XCTAssertTrue(session.cards.allSatisfy { $0.item.formats.count == 2 })
        XCTAssertTrue(session.tasks.isEmpty)
    }
}
