import Combine
import Foundation
import XCTest
@testable import LiveSession

private final class ShareLoginTransport: AuthTransport, Sendable {
    private let site: AccountSite

    init(site: AccountSite) {
        self.site = site
    }

    func startBilibiliQR(mode: BilibiliLoginMode) -> any BilibiliQRSession {
        fatalError("unused")
    }

    func refreshBilibili(cookies: [SessionCookie], meta: BilibiliLoginMeta?, force: Bool) async -> BilibiliRefreshResult {
        BilibiliRefreshResult(
            state: .offline, refreshed: false, refreshStatus: "failed",
            identity: nil, name: nil, vip: false, vipLabel: nil, cookies: cookies, meta: meta
        )
    }

    func logoutBilibili(cookies: [SessionCookie]) async {}

    func browserInfo(profileRoot: URL) async -> BrowserInfo {
        BrowserInfo(available: true, browsers: ["Chrome"], selected: "Chrome", used: false)
    }

    func openBrowser(profileRoot: URL, site: AccountSite) async -> BrowserOpenResult {
        BrowserOpenResult(ok: true, browser: "Chrome", pid: 4242)
    }

    func browserStatus(profileRoot: URL, browser: String?) async -> (running: Bool, pids: [Int32]) {
        (true, [4242])
    }

    func closeBrowser(profileRoot: URL, browser: String?) async -> Bool { true }

    func readBrowserCookies(profileRoot: URL, sites: [AccountSite], browser: String?) async -> BrowserReadResult {
        let cookie = SessionCookie(
            name: site == .douyin ? "sessionid" : "web_session",
            value: "synthetic-browser-" + site.rawValue,
            domain: site.rawValue + ".com",
            path: "/",
            secure: true,
            hostOnly: false,
            expires: nil
        )
        return BrowserReadResult(
            ok: true,
            browser: "Chrome",
            sites: [site: [cookie]],
            hasLogin: [site: true]
        )
    }

    func logoutBrowserSite(profileRoot: URL, site: AccountSite, browser: String?) async -> Bool { true }
    func clearBrowserProfiles(profileRoot: URL) async -> Bool { true }
    func hasVisibleWindow(pids: [Int32]) -> Bool { true }
}

extension WindowIntegrationTests {
    @MainActor
    func testSiteSharesReopenImportedAndWebAccountsInWindow() async throws {
        let initial = try await launch(persistent: true)
        await withCheckedContinuation { continuation in initial.shutdown { continuation.resume() } }
        let wrapper = work.appendingPathComponent("engine/macos/engine/media_engine.py")
        let code = try String(contentsOf: wrapper, encoding: .utf8)
        let setup = """
        from macos.tests.test_site_shares import install_window
        install_window(Path.cwd().parent)
        media_engine.main()
        """
        try code.replacingOccurrences(of: "media_engine.main()", with: setup)
            .write(to: wrapper, atomically: true, encoding: .utf8)

        let directory = work.resolvingSymlinksInPath().appendingPathComponent("library.accounts")
        let accounts = SiteAccounts(directory: directory, verify: { _, _ in .valid(identity: "sample") })
        let passphrase = UUID().uuidString
        try await accounts.create(passphrase: passphrase, confirmation: passphrase)
        let input = work.appendingPathComponent("selected.txt")
        let contents = """
        # Netscape HTTP Cookie File
        .douyin.com\tTRUE\t/\tTRUE\t0\tsessionid\tsynthetic-import-douyin
        .xiaohongshu.com\tTRUE\t/\tTRUE\t0\tweb_session\tsynthetic-import-xiaohongshu
        .x.com\tTRUE\t/\tTRUE\t0\tauth_token\tunselected-account
        """
        try contents.write(to: input, atomically: true, encoding: .utf8)
        let preview = try await accounts.preview(file: input)
        let selected = await accounts.confirm(preview, sites: [.douyin, .xiaohongshu])
        XCTAssertEqual(selected, [.douyin: .saved, .xiaohongshu: .saved])
        await accounts.lock()
        try await verifyShares(passphrase, entry: "import")
        XCTAssertEqual(try String(contentsOf: input, encoding: .utf8), contents)

        try await accounts.unlock(passphrase: passphrase)
        for site in [AccountSite.douyin, .xiaohongshu] {
            try await saveWebLogin(accounts, site: site, profileRoot: directory.appendingPathComponent("browser"))
        }
        await accounts.lock()
        try await verifyShares(passphrase, entry: "browser")
    }

    @MainActor
    private func saveWebLogin(_ accounts: SiteAccounts, site: AccountSite, profileRoot: URL) async throws {
        let transport = ShareLoginTransport(site: site)
        let browser = WebLogin(
            accounts: accounts,
            site: site,
            auth: transport,
            profileRoot: profileRoot,
            pollPause: { try await Task.sleep(for: .seconds(60)) }
        )
        await browser.start()
        XCTAssertEqual(browser.state, .waitingForBrowser)
        let change = await browser.confirm()
        XCTAssertEqual(change, .saved)
        XCTAssertEqual(browser.state, .closed)
    }

    @MainActor
    private func verifyShares(_ passphrase: String, entry: String) async throws {
        let session = try await connect(persistent: true)
        try await session.accounts.unlock(passphrase: passphrase)
        await session.refreshAccounts()
        XCTAssertEqual(session.accountStates[.x], .signedOut)
        let trace = work.appendingPathComponent("share.trace")
        for loggedIn in [false, true] {
            session.useLogin = loggedIn
            for site in [AccountSite.douyin, .xiaohongshu] {
                session.clear()
                let douyin = site == .douyin
                try Data().write(to: trace)
                session.input = "分享 https://" + (douyin ? "v.douyin.com/" : "xhslink.cn/a/") + "fixture/ 查看"
                session.parse()
                try await waitFor { !session.parsing }
                let card = try XCTUnwrap(session.cards.first, session.notice)
                XCTAssertEqual(card.revision != nil, loggedIn)
                XCTAssertEqual(card.item.platform, douyin ? "抖音" : "小红书")
                let high = !douyin && loggedIn
                XCTAssertTrue(card.format?.label.contains(high ? "360p" : "180p") == true)
                session.download(card)
                try await waitFor { session.activeCount == 0 }
                let job = try XCTUnwrap(session.tasks.first(where: { $0.cardID == card.id }), session.notice)
                XCTAssertEqual(job.status, .delivered, job.message)
                let saved = URL(fileURLWithPath: try XCTUnwrap(job.path))
                let reference = high ? work.appendingPathComponent("high.mp4") : samples.appendingPathComponent("clip.mp4")
                XCTAssertEqual(try Data(contentsOf: saved), try Data(contentsOf: reference))
                let routes = try String(contentsOf: trace, encoding: .utf8).split(separator: "\n").map(String.init)
                let identity = loggedIn ? entry : "anonymous"
                let expected = douyin
                    ? ["v.douyin.com " + identity, "www.iesdouyin.com anonymous"]
                    : ["xhslink.cn anonymous", "www.xiaohongshu.com " + identity]
                XCTAssertEqual(Set(routes), Set(expected + ["media.invalid anonymous"]))
            }
        }
        await withCheckedContinuation { continuation in session.shutdown { continuation.resume() } }
    }
}
