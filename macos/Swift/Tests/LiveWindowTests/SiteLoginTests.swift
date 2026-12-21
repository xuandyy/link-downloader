import Combine
import Foundation
import os
import XCTest
@testable import LiveSession
@testable import LiveWindow

private final class LoginVault: CredentialVault, Sendable {
    let protection: CredentialProtection
    init(_ protection: CredentialProtection = .available) { self.protection = protection }
    let values = OSAllocatedUnfairLock(initialState: [String: Data]())

    func readAll() throws -> [String: Data] { values.withLock { $0 } }
    func save(_ data: Data, site: String) throws { values.withLock { $0[site] = data } }
    func clear(site: String) throws { values.withLock { $0[site] = nil } }
}

private final class MockChromeTransport: AuthTransport, Sendable {
    struct State {
        var info = BrowserInfo(available: true, browsers: ["Chrome"], selected: "Chrome", used: false)
        var openResult = BrowserOpenResult(ok: true, browser: "Chrome", pid: 4321)
        var running = true
        var pids: [Int32] = [4321]
        var visibleWindows: [Bool?] = [true]
        var checkedPIDs: [[Int32]] = []
        var failStatus = false
        var readResult = BrowserReadResult(ok: true, browser: "Chrome", sites: [:], hasLogin: [:])
        var readHandler: (@Sendable (URL, [AccountSite], String?) async -> BrowserReadResult)?
        var openedSites: [AccountSite] = []
        var statusCount = 0
        var closeCount = 0
        var readCount = 0
    }

    let state = OSAllocatedUnfairLock(initialState: State())

    func startBilibiliQR(mode: BilibiliLoginMode) -> any BilibiliQRSession {
        fatalError("unused in SiteLoginTests")
    }

    func refreshBilibili(cookies: [SessionCookie], meta: BilibiliLoginMeta?, force: Bool) async -> BilibiliRefreshResult {
        BilibiliRefreshResult(
            state: .offline, refreshed: false, refreshStatus: "failed",
            identity: nil, name: nil, vip: false, vipLabel: nil, cookies: cookies, meta: meta
        )
    }

    func logoutBilibili(cookies: [SessionCookie]) async {}

    func browserInfo(profileRoot: URL) async -> BrowserInfo {
        state.withLock { $0.info }
    }

    func openBrowser(profileRoot: URL, site: AccountSite) async -> BrowserOpenResult {
        state.withLock {
            $0.openedSites.append(site)
            return $0.openResult
        }
    }

    func browserStatus(profileRoot: URL, browser: String?) async throws -> (running: Bool, pids: [Int32]) {
        try state.withLock {
            $0.statusCount += 1
            if $0.failStatus { throw AuthBridgeError.commandFailed }
            return ($0.running, $0.pids)
        }
    }

    func closeBrowser(profileRoot: URL, browser: String?) async -> Bool {
        state.withLock {
            $0.closeCount += 1
            $0.running = false
            return true
        }
    }

    func readBrowserCookies(profileRoot: URL, sites: [AccountSite], browser: String?) async -> BrowserReadResult {
        let (handler, fallback) = state.withLock { state -> ((@Sendable (URL, [AccountSite], String?) async -> BrowserReadResult)?, BrowserReadResult) in
            state.readCount += 1
            return (state.readHandler, state.readResult)
        }
        if let handler {
            return await handler(profileRoot, sites, browser)
        }
        return fallback
    }

    func logoutBrowserSite(profileRoot: URL, site: AccountSite, browser: String?) async -> Bool { true }
    func clearBrowserProfiles(profileRoot: URL) async -> Bool { true }

    func hasVisibleWindow(pids: [Int32]) throws -> Bool {
        try state.withLock { state in
            state.checkedPIDs.append(pids)
            if state.visibleWindows.isEmpty { return false }
            let result = state.visibleWindows.count == 1 ? state.visibleWindows[0] : state.visibleWindows.removeFirst()
            guard let result else { throw AuthBridgeError.commandFailed }
            return result
        }
    }
}

@MainActor
final class SiteLoginTests: XCTestCase {
    private let profileRoot = URL.temporaryDirectory.appending(component: "site-login-test-" + UUID().uuidString)

    private nonisolated func cookie(site: AccountSite, value: String = "synthetic-account") -> SessionCookie {
        switch site {
        case .douyin:
            return SessionCookie(name: "sessionid", value: value, domain: "douyin.com", path: "/", secure: true, hostOnly: false, expires: nil)
        case .xiaohongshu:
            return SessionCookie(name: "web_session", value: value, domain: "xiaohongshu.com", path: "/", secure: true, hostOnly: false, expires: nil)
        case .x:
            return SessionCookie(name: "auth_token", value: value, domain: "x.com", path: "/", secure: true, hostOnly: false, expires: nil)
        case .bilibili:
            return SessionCookie(name: "SESSDATA", value: value, domain: "bilibili.com", path: "/", secure: true, hostOnly: false, expires: nil)
        }
    }

    func testIsolatedProfileOpenAndExplicitConfirmSavesChromeLogin() async throws {
        let vault = LoginVault()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .valid(identity: "fixture") })
        let transport = MockChromeTransport()

        for site: AccountSite in [.douyin, .xiaohongshu, .x] {
            let targetCookie = cookie(site: site, value: "chrome-" + site.rawValue)
            let otherSite: AccountSite = site == .douyin ? .xiaohongshu : .douyin
            transport.state.withLock {
                $0.running = true
                $0.visibleWindows = [true]
                $0.readResult = BrowserReadResult(
                    ok: true,
                    browser: "Chrome",
                    sites: [site: [targetCookie], otherSite: [cookie(site: otherSite, value: "unrelated")]],
                    hasLogin: [site: true, otherSite: true]
                )
            }
            let login = WebLogin(
                accounts: accounts,
                site: site,
                auth: transport,
                profileRoot: profileRoot,
                pollPause: { try await Task.sleep(for: .seconds(60)) },
                now: { 1_700_000_500 }
            )
            await login.start()
            XCTAssertEqual(login.state, .waitingForBrowser)
            XCTAssertEqual(login.browserName, "Chrome")
            XCTAssertNil(try vault.read(site: site.rawValue))

            let change = await login.confirm()
            XCTAssertEqual(change, .saved)
            XCTAssertEqual(login.state, .closed)
            let auth = await accounts.authorization(site)
            XCTAssertEqual(auth?.cookies, [targetCookie])
            let summary = await accounts.snapshot().sites[site]
            let source = summary?.source
            XCTAssertEqual(source, .chrome)
            let browser = summary?.browserName
            XCTAssertEqual(browser, "Chrome")
            let refreshedAt = summary?.lastRefresh
            XCTAssertEqual(refreshedAt?.timeIntervalSince1970, 1_700_000_500)
        }

        // Cross-site isolation: reading cookies for douyin never saved xiaohongshu until xiaohongshu itself was confirmed.
        XCTAssertEqual(transport.state.withLock { $0.openedSites }, [.douyin, .xiaohongshu, .x])
        XCTAssertGreaterThanOrEqual(transport.state.withLock { $0.closeCount }, 3)
    }

    func testWindowCloseAutoExtractsViaVisibleWindowCheck() async throws {
        let vault = LoginVault()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .unsupported })
        let transport = MockChromeTransport()
        let xhsCookie = cookie(site: .xiaohongshu, value: "auto-extracted")
        transport.state.withLock {
            // Simulate macOS Chrome red-X quirk: process stays running, window visibility goes true -> false.
            $0.running = true
            $0.pids = [9001]
            $0.visibleWindows = [true, true, true, true, false]
            $0.readResult = BrowserReadResult(
                ok: true,
                browser: "Chrome",
                sites: [.xiaohongshu: [xhsCookie]],
                hasLogin: [.xiaohongshu: true]
            )
        }
        let login = WebLogin(
            accounts: accounts,
            site: .xiaohongshu,
            auth: transport,
            profileRoot: profileRoot,
            pollPause: { try Task.checkCancellation() }
        )
        let saved = expectation(description: "auto-extract saved login on window close")
        let cancellable = login.$outcome.compactMap { $0 }.first().sink { change in
            XCTAssertEqual(change, .saved)
            saved.fulfill()
        }
        defer { cancellable.cancel() }

        await login.start()
        await fulfillment(of: [saved], timeout: 5)
        XCTAssertEqual(login.state, .closed)
        XCTAssertEqual(transport.state.withLock { $0.closeCount }, 1)
        XCTAssertEqual(transport.state.withLock { $0.statusCount }, 2, "Check the profile at first sight and again when the window disappears")
        let auth = await accounts.authorization(.xiaohongshu)
        XCTAssertEqual(auth?.cookies, [xhsCookie])
    }

    func testUnavailableBrowserProbeDoesNotReportClosed() async {
        let transport = PythonAuthTransport(root: profileRoot)
        do {
            _ = try await transport.browserStatus(profileRoot: profileRoot, browser: "Chrome")
            XCTFail("A missing helper cannot confirm the browser has stopped")
        } catch { }
    }

    func testNoObservedBrowserWindowRequiresExplicitConfirmation() async {
        let accounts = SiteAccounts(vault: LoginVault(), verify: { _, _ in .unsupported })
        let transport = MockChromeTransport()
        transport.state.withLock {
            $0.running = false
            $0.pids = []
            $0.readResult = BrowserReadResult(ok: true, sites: [.x: [cookie(site: .x)]], hasLogin: [.x: true])
        }
        let login = WebLogin(accounts: accounts, site: .x, auth: transport, profileRoot: profileRoot,
                             pollPause: { try Task.checkCancellation() })
        let ready = expectation(description: "asks user instead of saving stale profile")
        let cancellable = login.$detail.filter { !$0.isEmpty }.first().sink { _ in ready.fulfill() }
        defer { cancellable.cancel() }
        await login.start()
        await fulfillment(of: [ready], timeout: 1)
        XCTAssertEqual(login.state, .waitingForBrowser)
        XCTAssertGreaterThan(transport.state.withLock { $0.statusCount }, 1)
        XCTAssertEqual(transport.state.withLock { $0.readCount }, 0)
        XCTAssertEqual(transport.state.withLock { $0.closeCount }, 0)
        let confirmed = await login.confirm()
        XCTAssertEqual(confirmed, .saved)
    }

    func testReusedVisiblePIDCannotHideProfileExitIndefinitely() async {
        let accounts = SiteAccounts(vault: LoginVault(), verify: { _, _ in .unsupported })
        let transport = MockChromeTransport()
        let ticks = OSAllocatedUnfairLock(initialState: 0)
        let finished = expectation(description: "noticed profile exit or reached probe limit")
        let login = WebLogin(accounts: accounts, site: .x, auth: transport, profileRoot: profileRoot, pollPause: {
            let tick = ticks.withLock { $0 += 1; return $0 }
            if tick == 2 {
                // An unrelated window now has the old PID. The isolated profile has exited.
                transport.state.withLock { $0.running = false; $0.pids = [] }
            } else if tick > 20 {
                finished.fulfill()
                throw CancellationError()
            }
        })
        let cancellable = login.$outcome.compactMap { $0 }.first().sink { _ in finished.fulfill() }
        defer { cancellable.cancel() }
        await login.start()
        await fulfillment(of: [finished], timeout: 2)
        XCTAssertEqual(transport.state.withLock { $0.statusCount }, 2)
        XCTAssertEqual(transport.state.withLock { $0.readCount }, 1)
        XCTAssertGreaterThan(ticks.withLock { $0 }, 10)
        await login.cancel()
    }

    func testProbeFailuresAndWindowOwnerChangeDoNotTriggerExtraction() async throws {
        let vault = LoginVault()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .unsupported })
        let transport = MockChromeTransport()
        let ticks = OSAllocatedUnfairLock(initialState: 0)
        let observed = expectation(description: "new profile process still visible")
        let login = WebLogin(accounts: accounts, site: .x, auth: transport, profileRoot: profileRoot, pollPause: {
            let tick = ticks.withLock { $0 += 1; return $0 }
            switch tick {
            case 1: break
            case 2: transport.state.withLock { $0.visibleWindows = [nil] }
            case 3: transport.state.withLock { $0.visibleWindows = [false]; $0.failStatus = true }
            case 4: transport.state.withLock {
                $0.failStatus = false
                $0.pids = [9002]
                $0.visibleWindows = [false, false]
            }
            case 5: transport.state.withLock { $0.visibleWindows = [true] }
            default:
                observed.fulfill()
                throw CancellationError()
            }
        })
        await login.start()
        await fulfillment(of: [observed], timeout: 2)
        XCTAssertEqual(login.state, .waitingForBrowser)
        XCTAssertTrue(login.detail.isEmpty)
        XCTAssertEqual(transport.state.withLock { $0.checkedPIDs.last }, [9002])
        XCTAssertEqual(transport.state.withLock { $0.closeCount }, 0)
        XCTAssertEqual(transport.state.withLock { $0.readCount }, 0)
        transport.state.withLock { $0.readResult = BrowserReadResult(ok: false, error: "read_failed") }
        let result = await login.confirm()
        XCTAssertEqual(result, .invalid)
        XCTAssertEqual(login.state, .failed)
        XCTAssertNil(try vault.read(site: "x"))
        await login.cancel()
    }

    func testClosingDuringVerificationNeverCommits() async throws {
        let vault = LoginVault()
        let started = expectation(description: "verification started")
        let (events, release) = AsyncStream<Void>.makeStream()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in
            started.fulfill()
            for await _ in events { break }
            return .valid(identity: "fixture")
        })
        let transport = MockChromeTransport()
        transport.state.withLock {
            $0.readResult = BrowserReadResult(
                ok: true,
                browser: "Chrome",
                sites: [.xiaohongshu: [cookie(site: .xiaohongshu)]],
                hasLogin: [.xiaohongshu: true]
            )
        }
        let login = WebLogin(
            accounts: accounts,
            site: .xiaohongshu,
            auth: transport,
            profileRoot: profileRoot,
            pollPause: { try await Task.sleep(for: .seconds(60)) }
        )
        await login.start()
        let pending = Task { await login.confirm() }
        await fulfillment(of: [started], timeout: 5)
        await login.cancel()
        release.finish()
        let change = await pending.value
        XCTAssertEqual(change, .stale)
        XCTAssertEqual(login.state, .closed)
        XCTAssertNil(try vault.read(site: "xiaohongshu"))
    }

    func testEarlyConfirmationKeepsSessionAndAllowsReopenRetry() async throws {
        let vault = LoginVault()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .unsupported })
        let transport = MockChromeTransport()
        transport.state.withLock {
            $0.readResult = BrowserReadResult(ok: true, browser: "Chrome", sites: [.xiaohongshu: []], hasLogin: [.xiaohongshu: false])
        }
        let login = WebLogin(
            accounts: accounts,
            site: .xiaohongshu,
            auth: transport,
            profileRoot: profileRoot,
            pollPause: { try await Task.sleep(for: .seconds(60)) }
        )
        await login.start()
        let early = await login.confirm()
        XCTAssertEqual(early, .invalid)
        XCTAssertEqual(login.state, .failed)
        XCTAssertFalse(login.detail.isEmpty)
        let repeated = await login.confirm()
        XCTAssertEqual(repeated, .stale)
        XCTAssertEqual(transport.state.withLock { $0.readCount }, 1)
        XCTAssertNil(try vault.read(site: "xiaohongshu"))

        // User clicks reopen and completes login.
        transport.state.withLock {
            $0.running = true
            $0.visibleWindows = [true]
            $0.readResult = BrowserReadResult(
                ok: true,
                browser: "Chrome",
                sites: [.xiaohongshu: [cookie(site: .xiaohongshu, value: "after-reopen")]],
                hasLogin: [.xiaohongshu: true]
            )
        }
        await login.reopen()
        XCTAssertEqual(login.state, .waitingForBrowser)
        let saved = await login.confirm()
        XCTAssertEqual(saved, .saved)
        XCTAssertEqual(login.state, .closed)
        let status = await accounts.status(.xiaohongshu)
        XCTAssertEqual(status, .pending)
        XCTAssertEqual(transport.state.withLock { $0.openedSites }, [.xiaohongshu, .xiaohongshu])
    }

    func testBrowserNotFoundGuidesUserAndCancelsOperation() async throws {
        let vault = LoginVault()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .unsupported })
        let transport = MockChromeTransport()
        transport.state.withLock {
            $0.info = BrowserInfo(available: false, browsers: [], selected: nil, used: false)
        }
        let login = WebLogin(accounts: accounts, site: .x, auth: transport, profileRoot: profileRoot)
        await login.start()
        XCTAssertEqual(login.state, .browserNotFound)
        XCTAssertTrue(transport.state.withLock { $0.openedSites.isEmpty })
        let late = await login.confirm()
        XCTAssertEqual(late, .stale)
        XCTAssertNil(try vault.read(site: "x"))
        _ = SiteLoginView(login: login, site: .x) { _ in XCTFail() }

        // Also verify browser-open returning mac_auth's "not_found" transitions cleanly to .browserNotFound.
        transport.state.withLock {
            $0.info = BrowserInfo(available: true, browsers: ["Chrome"], selected: "Chrome", used: false)
            $0.openResult = BrowserOpenResult(ok: false, error: "not_found", message: "没有找到浏览器")
        }
        let login2 = WebLogin(accounts: accounts, site: .douyin, auth: transport, profileRoot: profileRoot)
        await login2.start()
        XCTAssertEqual(login2.state, .browserNotFound)
        XCTAssertNil(try vault.read(site: "douyin"))
    }

    func testFailedVerificationLeavesSavedSitesUntouched() async throws {
        let vault = LoginVault()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .offline })
        let seed = SiteAccounts(vault: vault, verify: { _, _ in .unsupported })
        for site in [AccountSite.douyin, .xiaohongshu] {
            let attempt = await seed.begin(site)
            let op = try XCTUnwrap(attempt)
            let result = await seed.complete(op, cookies: [cookie(site: site, value: "previous")])
            XCTAssertEqual(result, .saved)
        }
        let old = vault.values.withLock { $0 }
        let transport = MockChromeTransport()
        transport.state.withLock {
            $0.readResult = BrowserReadResult(
                ok: true,
                browser: "Chrome",
                sites: [.xiaohongshu: [cookie(site: .xiaohongshu)]],
                hasLogin: [.xiaohongshu: true]
            )
        }
        let login = WebLogin(
            accounts: accounts,
            site: .xiaohongshu,
            auth: transport,
            profileRoot: profileRoot,
            pollPause: { try await Task.sleep(for: .seconds(60)) }
        )
        await login.start()
        let result = await login.confirm()
        XCTAssertEqual(result, .unavailable)
        XCTAssertEqual(login.state, .failed)
        XCTAssertEqual(vault.values.withLock { $0 }, old)

        let damaged = Data("earlier fixture".utf8)
        try vault.save(damaged, site: "xiaohongshu")
        await login.reopen()
        XCTAssertEqual(login.state, .failed)
        XCTAssertEqual(transport.state.withLock { $0.openedSites }, [.xiaohongshu])
        XCTAssertEqual(try vault.read(site: "xiaohongshu"), damaged)
        XCTAssertEqual(try vault.read(site: "douyin"), old["douyin"])
    }

    func testUnavailableProtectionNeverOpensBrowser() async {
        let accounts = SiteAccounts(vault: LoginVault(.unavailable), verify: { _, _ in .unsupported })
        let transport = MockChromeTransport()
        let login = WebLogin(accounts: accounts, site: .douyin, auth: transport, profileRoot: profileRoot)
        await login.start()
        XCTAssertEqual(login.state, .failed)
        XCTAssertTrue(transport.state.withLock { $0.openedSites.isEmpty })
        _ = SiteLoginView(login: login, site: .douyin) { _ in XCTFail() }
    }

    func testCancelDuringExtractingStillClosesBrowser() async throws {
        let vault = LoginVault()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .unsupported })
        let transport = MockChromeTransport()
        let readingStarted = expectation(description: "readBrowserCookies entered")
        let (gate, release) = AsyncStream<Void>.makeStream()
        let xCookie = cookie(site: .x, value: "in-flight-x")
        transport.state.withLock {
            $0.readHandler = { _, _, _ in
                readingStarted.fulfill()
                for await _ in gate { break }
                return BrowserReadResult(ok: true, browser: "Chrome", sites: [.x: [xCookie]], hasLogin: [.x: true])
            }
        }
        let login = WebLogin(
            accounts: accounts,
            site: .x,
            auth: transport,
            profileRoot: profileRoot,
            pollPause: { try await Task.sleep(for: .seconds(60)) }
        )
        await login.start()
        XCTAssertEqual(login.state, .waitingForBrowser)

        let confirmTask = Task { await login.confirm() }
        await fulfillment(of: [readingStarted], timeout: 5)
        XCTAssertEqual(login.state, .extracting)
        let closeCountBeforeCancel = transport.state.withLock { $0.closeCount }

        await login.cancel()
        release.finish()
        let change = await confirmTask.value
        XCTAssertEqual(change, .stale)
        XCTAssertEqual(login.state, .closed)
        XCTAssertGreaterThan(transport.state.withLock { $0.closeCount }, closeCountBeforeCancel)
        XCTAssertNil(try vault.read(site: "x"))
    }
}
