import XCTest
@testable import LiveSession

extension WindowIntegrationTests {
    func testBilibiliSubtitleLoginIsDistinctFromFetchFailure() throws {
        let result = try JSONDecoder().decode(SubtitleResult.self, from:
            Data(#"{"status":"failed","code":"subtitle_login_required"}"#.utf8))
        XCTAssertEqual(result.summary, "B 站要求登录后才能获取字幕")
    }

    @MainActor
    func testBilibiliCCAfterScanMatchesAccountAndEpisode() async throws {
        let initial = try await launch(persistent: true)
        await withCheckedContinuation { continuation in initial.shutdown { continuation.resume() } }
        let wrapper = work.appendingPathComponent("engine/macos/engine/media_engine.py")
        let code = try String(contentsOf: wrapper, encoding: .utf8)
        let setup = """
        from macos.tests.bilibili_samples import install
        install(Path.cwd().parent)
        media_engine.main()
        """
        try code.replacingOccurrences(of: "media_engine.main()", with: setup)
            .write(to: wrapper, atomically: true, encoding: .utf8)
        let session = try await connect(persistent: true)
        let source = "https://www.bilibili.com/video/" + "BV" + String(repeating: "1", count: 10) + "?p="
        session.input = "分享 " + source + "2"
        session.parse()
        try await waitFor { !session.parsing }
        let publicCard = try XCTUnwrap(session.cards.first, session.notice)
        XCTAssertEqual(publicCard.item.platform, "B站")
        XCTAssertTrue(publicCard.item.title.contains("p02"))
        XCTAssertTrue(publicCard.item.formats.first?.label.contains("320x180") == true)
        XCTAssertNil(publicCard.revision)

        // The simulated passport confirms the code in a temporary vault.
        // Reopen through the window so it selects the site and installs grants.
        let store = work.resolvingSymlinksInPath().appendingPathComponent("library.accounts")
        let accounts = SiteAccounts(directory: store, verify: { _, _ in .valid(identity: "873410265") })
        let passphrase = UUID().uuidString
        try await accounts.create(passphrase: passphrase, confirmation: passphrase)
        var polls = 0
        let scan = LoginCode(accounts: accounts, generate: { LoginChallenge(key: "sample", payload: "TEST") },
                             poll: { _ in
            polls += 1
            return polls == 1 ? .scanned : .confirmed([
                fixtureCookie("synthetic-session"),
                fixtureCookie("873410265", name: "DedeUserID"),
                fixtureCookie("synthetic-auxiliary", name: "bili_jct")
            ])
        }, pause: {})
        await scan.start().value
        XCTAssertEqual(scan.phase, .saved)
        XCTAssertNil(scan.image)
        XCTAssertEqual(polls, 2)
        await accounts.lock()
        try await session.accounts.unlock(passphrase: passphrase)
        await session.refreshAccounts()
        XCTAssertEqual(session.accountStates[.bilibili], .pending)
        let grant = await session.accounts.authorization(.bilibili)
        XCTAssertTrue(grant?.cookies == [fixtureCookie("synthetic-session")])
        session.saveSubtitles = true

        for episode in [2, 1, 3, 4, 5] {
            session.clear()
            session.input = "分享 " + source + String(episode)
            session.parse()
            try await waitFor { !session.parsing }
            if episode >= 4 {
                XCTAssertEqual(session.notice, session.advice(episode == 4 ? "access_denied" : "access_expired"))
                XCTAssertTrue(session.cards.isEmpty)
                continue
            }
            let card = try XCTUnwrap(session.cards.first, session.notice)
            XCTAssertTrue(card.item.title.contains("p0\(episode)"))
            XCTAssertNotNil(card.revision)
            let best = try XCTUnwrap(card.item.formats.first)
            if episode == 2 {
                XCTAssertTrue(best.label.contains("640x360"), best.label)
                XCTAssertEqual(best.codec, "avc1.64001e")
                XCTAssertNotEqual(best.label, publicCard.item.formats.first?.label)
            }
            session.select(card, formatID: best.formatId)
            session.download(try XCTUnwrap(session.cards.first))
            try await waitFor { session.activeCount == 0 }
            let job = try XCTUnwrap(session.tasks.first(where: { $0.cardID == card.id }), session.notice)
            XCTAssertEqual(job.status, .delivered, job.message)
            let video = URL(fileURLWithPath: try XCTUnwrap(job.path))
            let reference = episode == 2 ? work.appendingPathComponent("high.mp4") :
                samples.appendingPathComponent(episode == 1 ? "clip.mp4" : "other.mp4")
            XCTAssertEqual(try Data(contentsOf: video), try Data(contentsOf: reference))
            let track = try XCTUnwrap(job.subtitleResults.first, job.message)
            XCTAssertEqual(job.subtitleResults.count, 1)
            if episode == 2 {
                XCTAssertEqual(track.status, "delivered", track.summary)
                let srt = video.deletingPathExtension().appendingPathExtension("zh.srt")
                XCTAssertEqual(track.path, srt.path)
                XCTAssertEqual(try String(contentsOf: srt, encoding: .utf8),
                               "1\n00:00:00,250 --> 00:00:01,750\n第二集\n\n")
            } else {
                XCTAssertNil(track.path)
                XCTAssertEqual(track.status, episode == 1 ? "missing" : "failed")
                if episode == 3 { XCTAssertEqual(track.code, "fetch_failed") }
            }
        }

        let status = await session.accounts.logout(.bilibili)
        XCTAssertEqual(status, .signedOut)
        await session.refreshAccounts()
        session.clear()
        session.input = source + "2"
        session.parse()
        try await waitFor { !session.parsing }
        XCTAssertEqual(session.cards.first?.item.formats.first?.label, publicCard.item.formats.first?.label)

        // A cookie restricted to www cannot suppress the API's preview mode.
        let limited = AccountAuthorization(accountID: UUID(), version: UUID(), cookies: [
            SessionCookie(name: "SESSDATA", value: "synthetic-session", domain: "www.bilibili.com",
                          path: "/", secure: true, hostOnly: true, expires: nil)])
        let installed = await session.grants.install("bilibili", limited)
        XCTAssertTrue(installed)
        session.clear()
        session.begin(source + "2", revision: limited.version)
        try await waitFor { !session.parsing }
        XCTAssertEqual(session.cards.first?.item.formats.first?.label, publicCard.item.formats.first?.label)
    }
}
