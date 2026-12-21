import AppKit
import Combine
import os
import WebKit
import XCTest
@testable import LiveSession
@testable import LiveWindow

private final class LoginVault: CredentialVault, Sendable {
    let protection: CredentialProtection
    init(_ protection: CredentialProtection = .available) { self.protection = protection }
    let values = OSAllocatedUnfairLock(initialState: [String: Data]())

    func read(site: String) throws -> Data? { values.withLock { $0[site] } }
    func save(_ data: Data, site: String) throws { values.withLock { $0[site] = data } }
    func clear(site: String) throws { values.withLock { $0[site] = nil } }
}

@MainActor
final class SiteLoginTests: XCTestCase {
    private func open(_ accounts: SiteAccounts, _ site: AccountSite) async throws -> WebLogin {
        _ = NSApplication.shared
        let browser = WebLogin(accounts: accounts, site: site)
        let loaded = expectation(description: "controlled document ready")
        let observation = browser.$state.first { $0 == .ready || $0 == .restricted }.sink { _ in loaded.fulfill() }
        defer { observation.cancel() }
        await browser.start { view, url in
            XCTAssertEqual(url.host, site == .douyin ? "www.douyin.com" : "www.xiaohongshu.com")
            view.loadHTMLString("""
                <meta http-equiv="Content-Security-Policy" content="default-src 'none'">
                <h1>测试页面</h1>
                """, baseURL: url)
        }
        await fulfillment(of: [loaded], timeout: 12)
        XCTAssertEqual(browser.state, .ready)
        return browser
    }

    func testLocalPageRequiresConfirmationAndDoesNotShareCookies() async throws {
        let vault = LoginVault()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .valid(identity: "fixture") })
        let browser = try await open(accounts, .douyin)
        let store = try XCTUnwrap(browser.view?.configuration.websiteDataStore)
        XCTAssertFalse(store.isPersistent)
        for (name, domain) in [("sessionid", ".douyin.com"), ("web_session", ".xiaohongshu.com")] {
            let cookie = try XCTUnwrap(HTTPCookie(properties: [
                .domain: domain, .path: "/", .name: name, .value: "synthetic-account", .secure: "TRUE"
            ]))
            await store.httpCookieStore.setCookie(cookie)
        }
        XCTAssertNil(try vault.read(site: "douyin"))
        XCTAssertEqual(browser.host, "www.douyin.com")
        let change = await browser.confirm()
        XCTAssertEqual(change, .saved)
        XCTAssertNil(browser.view)
        let remaining = await store.httpCookieStore.allCookies()
        XCTAssertTrue(remaining.isEmpty)
        let login = await SiteAccounts(vault: vault, verify: { _, _ in .offline }).authorization(.douyin)
        XCTAssertEqual(login?.cookies.map(\.name), ["sessionid"])
        XCTAssertNil(try vault.read(site: "xiaohongshu"))
        let next = try await open(accounts, .xiaohongshu)
        let fresh = try XCTUnwrap(next.view?.configuration.websiteDataStore)
        XCTAssertFalse(fresh === store)
        let cookies = await fresh.httpCookieStore.allCookies()
        XCTAssertTrue(cookies.isEmpty)
        await next.cancel()
        XCTAssertNil(next.view)
        let late = await next.confirm()
        XCTAssertEqual(late, .stale)
        XCTAssertNil(try vault.read(site: "xiaohongshu"))
    }
}

extension SiteLoginTests {
    func testUnavailableProtectionNeverOpensPage() async {
        let accounts = SiteAccounts(vault: LoginVault(.unavailable), verify: { _, _ in .unsupported })
        let browser = WebLogin(accounts: accounts, site: .douyin)
        await browser.start { _, _ in XCTFail("must check before loading any page") }
        XCTAssertEqual(browser.state, .unavailable)
        XCTAssertNil(browser.view)
        _ = SiteLoginView(accounts: accounts, site: .douyin) { _ in XCTFail() }
    }

    private func setCookie(_ browser: WebLogin) async throws {
        let view = try XCTUnwrap(browser.view)
        let cookie = try XCTUnwrap(HTTPCookie(properties: [
            .domain: ".xiaohongshu.com", .path: "/", .name: "web_session",
            .value: "fixture-session", .secure: "TRUE"
        ]))
        await view.configuration.websiteDataStore.httpCookieStore.setCookie(cookie)
    }

    func testCrossSiteNavigationCannotBeConfirmed() async throws {
        let vault = LoginVault()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .valid(identity: nil) })
        let browser = try await open(accounts, .xiaohongshu)
        try await setCookie(browser)
        let restricted = expectation(description: "foreign page is blocked")
        let observation = browser.$state.first { $0 == .restricted }.sink { _ in restricted.fulfill() }
        defer { observation.cancel() }
        let view = try XCTUnwrap(browser.view)
        view.load(URLRequest(url: try XCTUnwrap(URL(string: "https://127.0.0.1/blocked"))))
        await fulfillment(of: [restricted], timeout: 5)
        let change = await browser.confirm()
        XCTAssertEqual(change, .stale)
        XCTAssertNil(try vault.read(site: "xiaohongshu"))
        await browser.cancel()
        XCTAssertNil(browser.view)
    }

    func testWebPageCloseRetiresLogin() async throws {
        let vault = LoginVault()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .valid(identity: nil) })
        let browser = try await open(accounts, .xiaohongshu)
        try await setCookie(browser)
        let view = try XCTUnwrap(browser.view)
        browser.webViewDidClose(view)
        let change = await browser.confirm()
        XCTAssertEqual(change, .stale)
        XCTAssertNil(try vault.read(site: "xiaohongshu"))
    }

    func testCancelRetiresPendingVerification() async throws {
        try await pendingVerification { browser, _ in await browser.cancel() }
    }

    func testClosingDuringVerificationNeverCommits() async throws {
        try await pendingVerification { browser, page in browser.webViewDidClose(page) }
        try await pendingVerification { browser, page in browser.webViewWebContentProcessDidTerminate(page) }
    }

    private func pendingVerification(_ stop: (WebLogin, WKWebView) async -> Void) async throws {
        let vault = LoginVault()
        let started = expectation(description: "verification started")
        let (events, release) = AsyncStream<Void>.makeStream()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in
            started.fulfill()
            for await _ in events { break }
            return .valid(identity: "fixture")
        })
        let browser = try await open(accounts, .xiaohongshu)
        try await setCookie(browser)
        let pending = Task { await browser.confirm() }
        await fulfillment(of: [started], timeout: 5)
        await stop(browser, try XCTUnwrap(browser.view))
        release.finish()
        let change = await pending.value
        XCTAssertEqual(change, .stale)
        XCTAssertNil(try vault.read(site: "xiaohongshu"))
    }

    func testFailedVerificationLeavesSavedSitesUntouched() async throws {
        let vault = LoginVault()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .offline })
        let old = Data("earlier fixture".utf8)
        try vault.save(old, site: "douyin")
        try vault.save(old, site: "xiaohongshu")
        let browser = try await open(accounts, .xiaohongshu)
        try await setCookie(browser)
        let result = await browser.confirm()
        XCTAssertEqual(result, .unavailable)
        XCTAssertEqual(try vault.read(site: "douyin"), old)
        XCTAssertEqual(try vault.read(site: "xiaohongshu"), old)
    }
}

extension SiteLoginTests {
    func testBlockedChildFrameKeepsBothLoginPagesUsable() async throws {
        _ = NSApplication.shared
        for site: AccountSite in [.douyin, .xiaohongshu] {
            let vault = LoginVault()
            let accounts = SiteAccounts(vault: vault, verify: { _, _ in .unsupported })
            let browser = WebLogin(accounts: accounts, site: site)
            let loaded = expectation(description: "main document finished")
            let observation = browser.$state.first { $0 == .ready || $0 == .restricted }.sink { _ in loaded.fulfill() }
            defer { observation.cancel() }
            await browser.start { view, url in
                view.loadHTMLString("""
                    <iframe src="about:blank"></iframe>
                    <iframe src="https://127.0.0.1/foreign"></iframe>
                    """, baseURL: url)
            }
            await fulfillment(of: [loaded], timeout: 10)
            XCTAssertEqual(browser.state, .ready, site.rawValue)
            XCTAssertNil(try vault.read(site: site.rawValue))
            await browser.cancel()
        }
    }

    func testEarlyConfirmationKeepsPageUntilExplicitRetry() async throws {
        let vault = LoginVault()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .unsupported })
        let browser = try await open(accounts, .xiaohongshu)
        let page = try XCTUnwrap(browser.view)
        let early = await browser.confirm()
        XCTAssertEqual(early, .invalid)
        XCTAssertEqual(browser.state, .ready)
        XCTAssertTrue(page === browser.view)
        try await setCookie(browser)
        XCTAssertNil(try vault.read(site: "xiaohongshu"))
        let change = await browser.confirm()
        XCTAssertEqual(change, .saved)
        let status = await accounts.status(.xiaohongshu)
        XCTAssertEqual(status, .pending)
        XCTAssertNil(browser.view)
    }

    func testNetworkFailureDoesNotReportSiteRestrictionOrSave() async throws {
        let vault = LoginVault()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .unsupported })
        let browser = try await open(accounts, .xiaohongshu)
        try await setCookie(browser)
        let page = try XCTUnwrap(browser.view)
        browser.webView(page, didFailProvisionalNavigation: nil, withError: URLError(.notConnectedToInternet))
        XCTAssertEqual(browser.state, .loadFailed)
        let result = await browser.confirm()
        XCTAssertEqual(result, .stale)
        XCTAssertNil(try vault.read(site: "xiaohongshu"))
        await browser.cancel()
    }

    func testDeniedAuxiliaryNavigationsStayBlockedAndHTTPFailureClosesMainPage() async throws {
        let accounts = SiteAccounts(vault: LoginVault(), verify: { _, _ in .unsupported })
        let browser = try await open(accounts, .douyin)
        let site = URL(string: "https://www.douyin.com/")
        let other = URL(string: "https://douyin.com.example.invalid/")
        XCTAssertEqual(browser.actionPolicy(site, mainFrame: nil, download: false), .cancel)
        for url in [URL(string: "about:blank"), URL(string: "http://www.douyin.com/"), other] {
            XCTAssertEqual(browser.actionPolicy(url, mainFrame: false, download: false), .cancel)
        }
        XCTAssertEqual(browser.actionPolicy(site, mainFrame: false, download: true), .cancel)
        XCTAssertEqual(browser.actionPolicy(site, mainFrame: false, download: false), .allow)
        XCTAssertEqual(browser.responsePolicy(other, mainFrame: false, displayable: true, status: 200), .cancel)
        XCTAssertEqual(browser.responsePolicy(site, mainFrame: false, displayable: true, status: 403), .cancel)
        XCTAssertEqual(browser.state, .ready)
        XCTAssertEqual(browser.responsePolicy(site, mainFrame: true, displayable: true, status: 403), .cancel)
        XCTAssertEqual(browser.state, .httpError(403))
        let change = await browser.confirm()
        XCTAssertEqual(change, .stale)
        await browser.cancel()
    }
}
