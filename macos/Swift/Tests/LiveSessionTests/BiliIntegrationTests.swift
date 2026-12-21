import XCTest
@testable import LiveSession

extension WindowIntegrationTests {
    @MainActor
    private func launchFavorites(personal: Bool = false) async throws -> WindowSession {
        let initial = try await launch(persistent: true)
        await withCheckedContinuation { continuation in initial.shutdown { continuation.resume() } }
        let wrapper = work.appendingPathComponent("engine/macos/engine/media_engine.py")
        let code = try String(contentsOf: wrapper, encoding: .utf8)
        let setup = """
        from macos.tests.bili_samples import install
        install(Path.cwd().parent, personal=\(personal ? "True" : "False"))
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

    @MainActor
    func testPostsAndSeasonKeepOneSelectionAcrossSources() async throws {
        let session = try await launchFavorites()
        session.input = "https://space.bilibili.com/42"
        session.parse()
        try await waitFor { !session.parsing && session.videoList?.loading != true }
        let posts = try XCTUnwrap(session.videoList, session.notice)
        XCTAssertEqual(posts.entries.map(\.title), ["投稿", "共有"], posts.message)
        let shared = try XCTUnwrap(posts.entries.last)
        session.toggleVideo(shared)

        session.loadVideoSources()
        try await waitFor { session.videoList?.loading == false }
        let sources = try XCTUnwrap(session.videoList?.sources)
        XCTAssertEqual(sources.map(\.key), ["up:42", "season:42:7"])
        session.switchVideos("season:42:7")
        try await waitFor { session.videoList?.loading == false }
        let season = try XCTUnwrap(session.videoList)
        XCTAssertEqual(season.entries.map(\.title), ["合集独有", "共有"], season.message)
        XCTAssertEqual(season.selected, [shared.url])
        session.selectVideos(.all, matching: "")
        XCTAssertEqual(session.videoList?.selected.count, 2)

        session.switchVideos("up:42")
        try await waitFor { session.videoList?.loading == false }
        XCTAssertEqual(session.videoList?.entries, posts.entries)
        XCTAssertEqual(try biliRequests(), ["posts", "season"])
        session.toggleVideo(try XCTUnwrap(posts.entries.first))
        let expected = posts.entries + [try XCTUnwrap(season.entries.first)]
        XCTAssertEqual(session.videoList?.orderedSelection, expected)
        session.joinVideos(download: false)
        try await waitFor { session.videoBatch?.running == false }
        XCTAssertEqual(try biliRequests().filter { $0.hasPrefix("BV") }, ["BV1111111111", "BV1222222222", "BV1444444444"])
        XCTAssertEqual(session.cards.count, 3)
        XCTAssertTrue(session.tasks.isEmpty)
    }

    @MainActor
    func testAutoDownloadProtectsUnrelatedCardsEpisodesAndSameNameFiles() async throws {
        let session = try await launchFavorites()
        session.useQualityInName(false)
        try await waitFor { !session.savingSettings }
        session.saveSubtitles = true
        try FileManager.default.createDirectory(at: session.directory, withIntermediateDirectories: true)
        let original = session.directory.appendingPathComponent("同名.mp4")
        let untouched = Data("原件".utf8)
        try untouched.write(to: original, options: .withoutOverwriting)

        session.input = "BV1444444444"
        session.parse()
        try await waitFor { !session.parsing }
        let unrelated = try XCTUnwrap(session.cards.first, session.notice)
        session.input = "https://www.bilibili.com/list/ml91"
        session.parse()
        try await waitFor { !session.parsing && session.videoList?.loading != true }
        let list = try XCTUnwrap(session.videoList, session.notice)
        XCTAssertEqual(list.entries.count, 3)
        session.selectVideos(.all, matching: "")
        XCTAssertTrue(session.tasks.isEmpty)
        session.joinVideos(download: true)
        session.joinVideos(download: true)
        try await waitFor { session.videoBatch?.running == false && session.activeCount == 0 }

        XCTAssertEqual(session.tasks.map(\.status), [.delivered, .delivered])
        XCTAssertFalse(session.tasks.contains { $0.cardID == unrelated.id })
        let multi = try XCTUnwrap(session.cards.first { $0.source == list.entries.last?.url })
        XCTAssertEqual(multi.item.needsEpisode, true)
        XCTAssertFalse(session.tasks.contains { $0.cardID == multi.id })
        XCTAssertTrue(session.videoBatch?.rows.last?.status.contains("确认") == true)
        XCTAssertEqual(try Data(contentsOf: original), untouched)
        let paths = session.tasks.compactMap(\.path)
        XCTAssertEqual(Set(paths.map { URL(fileURLWithPath: $0).lastPathComponent }), ["同名 (2).mp4", "同名 (3).mp4"])
        for (index, entry) in list.entries.prefix(2).enumerated() {
            let card = try XCTUnwrap(session.cards.first { $0.source == entry.url })
            let job = try XCTUnwrap(session.tasks.first { $0.cardID == card.id })
            let saved = URL(fileURLWithPath: try XCTUnwrap(job.path))
            let reference = index == 0 ? work.appendingPathComponent("high.mp4") : samples.appendingPathComponent("clip.mp4")
            XCTAssertEqual(try Data(contentsOf: saved), try Data(contentsOf: reference))
            let track = try XCTUnwrap(job.subtitleResults.first)
            XCTAssertEqual(track.status, index == 0 ? "delivered" : "missing", track.summary)
            if index == 0 {
                let srt = saved.deletingPathExtension().appendingPathExtension("zh.srt")
                XCTAssertEqual(track.path, srt.path)
                XCTAssertTrue(try String(contentsOf: srt, encoding: .utf8).contains("第一项"))
            }
        }
        session.refreshHistory()
        try await waitFor { !session.historyBusy }
        XCTAssertEqual(Set(session.history.compactMap(\.path)), Set(paths))
    }

    @MainActor
    func testListFailureIgnoresUnknownDiagnosticsAndStillRetiresExpiredAccess() throws {
        let session = WindowSession(root: work, downloadsFolder: work)
        session.videoList = VideoList(url: "mine")
        func fail(_ fields: [String: Any]) throws {
            session.listRead = ListRead(id: 1, short: false, all: false)
            session.videoList?.loading = true
            try session.receiveList(JSONSerialization.data(withJSONObject: fields))
        }
        try fail(["event": "list_end", "code": "access_denied", "stage": "account", "siteCode": -101])
        XCTAssertTrue(session.videoList?.message.contains("登录") == true)
        XCTAssertTrue(session.videoList?.message.contains("-101") == true)
        try fail(["event": "list_end", "code": "site_restricted", "stage": "secret", "httpStatus": 999, "siteCode": 123456])
        XCTAssertEqual(session.videoList?.message, "B 站限制访问，已停止读取。")
        try fail(["event": "list_end", "code": "access_expired", "stage": "account", "siteCode": "malformed"])
        XCTAssertNil(session.videoList)
        XCTAssertTrue(session.notice.contains("登录已失效"))
    }

    @MainActor
    func testPersonalFolderGrantAndSelectionRetireWhenLocked() async throws {
        try await personalList(swapDuringRedirect: false)
    }

    @MainActor
    func testShortListRedirectDoesNotAdoptReplacementAccount() async throws {
        try await personalList(swapDuringRedirect: true)
    }

    @MainActor
    private func personalList(swapDuringRedirect: Bool) async throws {
        let session = try await launchFavorites(personal: true)
        let store = work.resolvingSymlinksInPath().appendingPathComponent("library.accounts")
        let seed = SiteAccounts(directory: store, verify: { _, cookies in
            .valid(identity: cookies.first?.value == "synthetic-first" ? "42" : "84")
        })
        let phrase = UUID().uuidString
        try await seed.create(passphrase: phrase, confirmation: phrase)
        func signIn(_ token: String) async throws {
            let op = await seed.begin(.bilibili)
            let saved = await seed.complete(try XCTUnwrap(op), cookies: [fixtureCookie(token)], source: .biliWeb)
            XCTAssertEqual(saved, .saved)
            await seed.lock()
            try await session.accounts.unlock(passphrase: phrase)
            if token == "synthetic-first" { await session.refreshAccounts() }
        }
        try await signIn("synthetic-first")
        let grant = await session.accounts.authorization(.bilibili)
        let revision = try XCTUnwrap(grant?.version)
        XCTAssertFalse(FileManager.default.fileExists(atPath: work.appendingPathComponent("bili.trace").path))
        session.discardVideoParse()
        let restriction = work.appendingPathComponent("restrict-folders")
        if !swapDuringRedirect { try Data().write(to: restriction) }
        session.openMyVideos()
        try await waitFor { !session.parsing && session.videoList?.loading != true }
        if !swapDuringRedirect {
            XCTAssertEqual(session.videoList?.message, "B 站限制访问，已停止读取。（创建的收藏夹 · HTTP 200 · 站点码 -352）")
            try FileManager.default.removeItem(at: restriction)
            session.readVideos()
            try await waitFor { session.videoList?.loading == false }
        }
        let list = try XCTUnwrap(session.videoList, session.notice)
        XCTAssertEqual(Set(list.sources.map(\.key)), ["fav:123", "fav:91", "season:42:7", "fav:300", "watchlater"])
        XCTAssertEqual(list.revision, revision)
        XCTAssertNil(list.source)
        XCTAssertFalse(try biliRequests().contains("favorites"))
        session.switchVideos("fav:123")
        try await waitFor { session.videoList?.loading == false }
        let entries = try XCTUnwrap(session.videoList?.entries)
        let choice = try XCTUnwrap(entries.last)
        session.toggleVideo(choice)
        if !swapDuringRedirect {
            session.switchVideos("fav:91")
            try await waitFor { session.videoList?.loading == false }
            XCTAssertEqual(session.videoList?.message, "B 站限制访问，已停止读取。（收藏夹视频 · HTTP 412）")
            XCTAssertEqual(session.videoList?.source?.key, "fav:123")
            XCTAssertEqual(session.videoList?.orderedSelection, [choice])
        }
        session.joinVideos(download: false)
        try await waitFor { session.videoBatch?.running == false }
        XCTAssertEqual(session.cards.map(\.source), [choice.url])
        let card = try XCTUnwrap(session.cards.first, session.notice)
        XCTAssertEqual(card.revision, revision)
        XCTAssertTrue(card.format?.label.contains("640x360") == true)

        session.showVideos()
        session.toggleVideo(try XCTUnwrap(entries.first))
        XCTAssertEqual(session.videoList?.selected.count, 1)
        var redirect: FileHandle?
        if swapDuringRedirect {
            session.clear()
            let gate = work.appendingPathComponent("redirect")
            XCTAssertEqual(mkfifo(gate.path, 0o600), 0)
            let fd = open(gate.path, O_RDWR | O_NONBLOCK)
            XCTAssertGreaterThanOrEqual(fd, 0)
            let release = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
            session.input = "https://b23.tv/list"
            session.parse()
            try await waitFor { (try? self.biliRequests().last) == "short" }
            redirect = release
        }
        let beforeLock = try biliRequests()
        await session.accounts.lock()
        try await waitFor { session.videoList == nil }
        XCTAssertNil(session.videoList)
        XCTAssertNil(session.videoBatch)
        try await seed.unlock(passphrase: phrase)
        try await signIn("synthetic-second")
        if let redirect {
            await session.refreshAccounts()
            try redirect.write(contentsOf: Data([1]))
        } else {
            // The screen still represents the original account while the vault has changed.
            session.openMyVideos()
        }
        try await waitFor { !session.parsing }
        XCTAssertNil(session.videoList)
        await session.refreshAccounts()
        let replacement = await session.accounts.authorization(.bilibili)
        XCTAssertNotEqual(try XCTUnwrap(replacement?.accountID), grant?.accountID)
        XCTAssertTrue(session.ready, session.notice)
        XCTAssertFalse(session.grants.current(.bilibili, try XCTUnwrap(replacement?.version)))
        session.showVideos()
        session.joinVideos(download: true)
        session.refreshHistory()
        try await waitFor { !session.historyBusy }
        XCTAssertTrue(session.history.isEmpty)
        XCTAssertTrue(session.tasks.isEmpty)
        XCTAssertNil(session.videoList)
        XCTAssertEqual(try biliRequests(), beforeLock)
    }
}
