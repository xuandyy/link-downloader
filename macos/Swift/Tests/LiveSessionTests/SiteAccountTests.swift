import Foundation
import os
import XCTest
@testable import LiveSession

final class FixtureVault: CredentialVault, Sendable {
    let available = OSAllocatedUnfairLock(initialState: true)
    var protection: CredentialProtection { available.withLock { $0 ? .available : .unavailable } }
    let values = OSAllocatedUnfairLock(initialState: [String: Data]())
    let blocked = OSAllocatedUnfairLock(initialState: Set<String>())

    let reads = OSAllocatedUnfairLock(initialState: 0)
    func readAll() throws -> [String: Data] {
        reads.withLock { $0 += 1 }
        return values.withLock { $0 }
    }

    func save(_ data: Data, site: String) throws {
        if blocked.withLock({ $0.contains(site) }) { throw CredentialVaultError.writeFailed }
        values.withLock { $0[site] = data }
    }

    func clear(site: String) throws {
        if blocked.withLock({ $0.contains(site) }) { throw CredentialVaultError.clearFailed }
        values.withLock { $0[site] = nil }
    }
}

final class AccountMockTransport: AuthTransport, Sendable {
    struct State {
        var beforeRefreshReply: (@Sendable () async -> Void)?
        var biliRefreshHandler: (@Sendable ([SessionCookie], BilibiliLoginMeta?, Bool) -> BilibiliRefreshResult)?
        var browserReadHandler: (@Sendable (URL, [AccountSite], String?) -> BrowserReadResult)?
        var biliLogoutCalls: [[SessionCookie]] = []
        var browserLogoutCalls: [(URL, AccountSite, String?)] = []
        var browserReadBrowsers: [String?] = []
        var browserClearCalls: [URL] = []
        var browserLogoutResult = true
        var browserClearResult = true
        var openCount = 0
        var browserReadCount = 0
        var biliRefreshCount = 0
    }
    let state = OSAllocatedUnfairLock(initialState: State())

    func startBilibiliQR(mode: BilibiliLoginMode) -> any BilibiliQRSession {
        fatalError("unused in SiteAccountTests")
    }

    func refreshBilibili(cookies: [SessionCookie], meta: BilibiliLoginMeta?, force: Bool) async -> BilibiliRefreshResult {
        let handler = state.withLock { state -> (@Sendable ([SessionCookie], BilibiliLoginMeta?, Bool) -> BilibiliRefreshResult)? in
            state.biliRefreshCount += 1
            return state.biliRefreshHandler
        }
        await state.withLock { $0.beforeRefreshReply }?()
        if let handler {
            return handler(cookies, meta, force)
        }
        return BilibiliRefreshResult(
            state: .offline, refreshed: false, refreshStatus: "failed",
            identity: nil, name: nil, vip: false, vipLabel: nil, cookies: cookies, meta: meta
        )
    }

    func logoutBilibili(cookies: [SessionCookie]) async {
        state.withLock { $0.biliLogoutCalls.append(cookies) }
    }

    func browserInfo(profileRoot: URL) async -> BrowserInfo {
        BrowserInfo(available: true, browsers: ["Chrome"], selected: "Chrome", used: true)
    }

    func openBrowser(profileRoot: URL, site: AccountSite) async -> BrowserOpenResult {
        state.withLock { $0.openCount += 1 }
        return BrowserOpenResult(ok: true, browser: "Chrome", pid: 100)
    }

    func browserStatus(profileRoot: URL, browser: String?) async -> (running: Bool, pids: [Int32]) { (false, []) }
    func closeBrowser(profileRoot: URL, browser: String?) async -> Bool { true }

    func readBrowserCookies(profileRoot: URL, sites: [AccountSite], browser: String?) async -> BrowserReadResult {
        let handler = state.withLock { state -> (@Sendable (URL, [AccountSite], String?) -> BrowserReadResult)? in
            state.browserReadCount += 1
            state.browserReadBrowsers.append(browser)
            return state.browserReadHandler
        }
        return handler?(profileRoot, sites, browser) ?? BrowserReadResult(ok: false, error: "unconfigured")
    }

    func logoutBrowserSite(profileRoot: URL, site: AccountSite, browser: String?) async -> Bool {
        state.withLock {
            $0.browserLogoutCalls.append((profileRoot, site, browser))
            return $0.browserLogoutResult
        }
    }

    func clearBrowserProfiles(profileRoot: URL) async -> Bool {
        state.withLock {
            $0.browserClearCalls.append(profileRoot)
            return $0.browserClearResult
        }
    }

    func hasVisibleWindow(pids: [Int32]) -> Bool { false }
}

func fixtureCookie(_ value: String, name: String = "SESSDATA", domain: String = "bilibili.com",
                   expires: Double? = nil) -> SessionCookie {
    SessionCookie(name: name, value: value, domain: domain, path: "/", secure: true, hostOnly: false, expires: expires)
}

final class SiteAccountTests: XCTestCase {
    func testInitialBilibiliLoginMatchesRecheck() throws {
        let root = (0..<5).reduce(URL(fileURLWithPath: #filePath)) { url, _ in url.deletingLastPathComponent() }
        let data = try Data(contentsOf: root.appendingPathComponent("macos/tests/bili_nav.json"))
        let cases = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [[String: Any]])
        for item in cases {
            let body = try JSONSerialization.data(withJSONObject: XCTUnwrap(item["body"]))
            switch LoginService.bilibiliVerification(body) {
            case .valid(let identity):
                XCTAssertEqual(item["state"] as? String, "valid")
                XCTAssertEqual(identity, item["identity"] as? String)
            case .expired: XCTAssertEqual(item["state"] as? String, "expired")
            case .offline: XCTAssertEqual(item["state"] as? String, "offline")
            case .unsupported: XCTFail("Bilibili supports account verification")
            }
        }
    }

    func testStatusAndIdentityAcrossRechecksAndRestart() async throws {
        let db = FixtureVault()
        let verification = OSAllocatedUnfairLock(initialState: AccountVerification.valid(identity: "one"))
        let verify: AccountVerifier = { _, _ in verification.withLock { $0 } }
        let accounts = SiteAccounts(vault: db, verify: verify)
        let empty = await accounts.status(.bilibili)
        XCTAssertEqual(empty, .signedOut)
        let operation = await accounts.begin(.bilibili)
        let change = await accounts.complete(try XCTUnwrap(operation), cookies: [fixtureCookie("a")])
        XCTAssertEqual(change, .saved)
        let first = await accounts.authorization(.bilibili)
        XCTAssertNotNil(first)
        let reopened = SiteAccounts(vault: db, verify: verify)
        let pending = await reopened.status(.bilibili)
        XCTAssertEqual(pending, .pending)
        let valid = await reopened.recheck(.bilibili)
        XCTAssertEqual(valid, .valid)
        let second = await reopened.authorization(.bilibili)
        XCTAssertEqual(first?.accountID, second?.accountID)
        XCTAssertNotEqual(first?.version, second?.version)
        verification.withLock { $0 = .offline }
        let offline = await reopened.recheck(.bilibili)
        XCTAssertEqual(offline, .unavailable)
        verification.withLock { $0 = .unsupported }
        let unknown = await reopened.recheck(.bilibili)
        XCTAssertEqual(unknown, .pending)
        verification.withLock { $0 = .expired }
        let expired = await reopened.recheck(.bilibili)
        XCTAssertEqual(expired, .expired)
        let after = await SiteAccounts(vault: db, verify: verify).authorization(.bilibili)
        XCTAssertNil(after)
    }
}

extension SiteAccountTests {
    func testExitRevokesImmediatelyRejectsDelayedVerificationAndRetriesAfterRestart() async throws {
        let db = FixtureVault()
        let folder = URL.temporaryDirectory.appending(component: UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false,
                                                attributes: [.posixPermissions: 0o700])
        defer { try? FileManager.default.removeItem(at: folder) }
        let revoked = OSAllocatedUnfairLock(initialState: [UUID]())
        let notify = expectation(description: "verification in flight")
        let (replies, release) = AsyncStream<Void>.makeStream()
        let accounts = SiteAccounts(vault: db, revocationDirectory: folder, verify: { _, cookies in
            if cookies.first?.value == "delayed" {
                notify.fulfill()
                for await _ in replies { break }
            }
            return .unsupported
        }, didRevoke: { _, version in revoked.withLock { $0.append(version) } })
        let auth = try await save(accounts, "first")
        let other = await accounts.begin(.douyin)
        let change = await accounts.complete(try XCTUnwrap(other), cookies: [
            fixtureCookie("other", name: "sessionid", domain: "douyin.com")
        ])
        XCTAssertEqual(change, .saved)
        let op = await accounts.begin(.bilibili)
        let task = Task { try await accounts.complete(XCTUnwrap(op), cookies: [fixtureCookie("delayed")]) }
        await fulfillment(of: [notify], timeout: 3)
        db.blocked.withLock { _ = $0.insert("bilibili") }
        let result = await accounts.logout(.bilibili)
        XCTAssertEqual(result, .clearFailed)
        XCTAssertEqual(revoked.withLock { $0 }, [auth.version])
        release.yield()
        let stale = try await task.value
        XCTAssertEqual(stale, .stale)
        let reopened = SiteAccounts(vault: db, revocationDirectory: folder, verify: { _, _ in .unsupported })
        let blocked = await reopened.authorization(.bilibili)
        XCTAssertNil(blocked)
        let failed = await reopened.status(.bilibili)
        XCTAssertEqual(failed, .clearFailed)
        db.blocked.withLock { $0.removeAll() }
        let cleared = await reopened.logout(.bilibili)
        XCTAssertEqual(cleared, .signedOut)
        XCTAssertNil(try db.read(site: "bilibili"))
        let available = await reopened.status(.douyin)
        XCTAssertEqual(available, .pending)
    }

    private func save(_ accounts: SiteAccounts, _ value: String) async throws -> AccountAuthorization {
        let op = await accounts.begin(.bilibili)
        let change = await accounts.complete(try XCTUnwrap(op), cookies: [fixtureCookie(value)])
        XCTAssertEqual(change, .saved)
        let auth = await accounts.authorization(.bilibili)
        return try XCTUnwrap(auth)
    }

    func testReplacementOnlyRetainsAccountOnVerifiedMatch() async throws {
        let db = FixtureVault()
        let identity = OSAllocatedUnfairLock(initialState: "one")
        let revoked = OSAllocatedUnfairLock(initialState: [UUID]())
        let accounts = SiteAccounts(vault: db, verify: { _, _ in .valid(identity: identity.withLock { $0 }) },
                                    didRevoke: { _, version in revoked.withLock { $0.append(version) } })
        let first = try await save(accounts, "first")
        let stale = await accounts.begin(.bilibili)
        let second = try await save(accounts, "second")
        XCTAssertEqual(first.accountID, second.accountID)
        XCTAssertNotEqual(first.version, second.version)
        let late = await accounts.complete(try XCTUnwrap(stale), cookies: [fixtureCookie("first")])
        XCTAssertEqual(late, .stale)
        identity.withLock { $0 = "two" }
        let third = try await save(accounts, "third")
        XCTAssertNotEqual(first.accountID, third.accountID)
        XCTAssertEqual(revoked.withLock { $0 }, [first.version, second.version])
        db.blocked.withLock { _ = $0.insert("bilibili") }
        let op = await accounts.begin(.bilibili)
        let failure = await accounts.complete(try XCTUnwrap(op), cookies: [fixtureCookie("fourth")])
        XCTAssertEqual(failure, .unavailable)
        let after = await accounts.authorization(.bilibili)
        XCTAssertEqual(third.version, after?.version)
    }

    func testShareDomainsNeverReceiveCredentialsAndAuxiliaryExpiryDoesNotExpireLogin() {
        for host in ["rednote.com", "m.xhslink.cn", "xhslink.com"] {
            XCTAssertEqual(AccountSite.forHost(host), .xiaohongshu)
            XCTAssertNil(AccountSite.cookieOwner(host))
        }
        XCTAssertNil(AccountSite.forHost("evilxiaohongshu.com"))
        let key = fixtureCookie("key", name: "web_session", domain: "xiaohongshu.com", expires: 9)
        let aux = fixtureCookie("aux", name: "extra", domain: "xiaohongshu.com", expires: 5)
        XCTAssertEqual(AccountSite.xiaohongshu.usable([key, aux], now: 5), [key])
        XCTAssertNil(AccountSite.xiaohongshu.usable([key, aux], now: 9))
        XCTAssertNil(AccountSite.xiaohongshu.usable([aux], now: 1))
    }
}

extension SiteAccountTests {
    func testLogoutRevokesBeforeCheckingStorageAvailability() async throws {
        let db = FixtureVault()
        let accounts = SiteAccounts(vault: db, verify: { _, _ in .unsupported })
        _ = try await save(accounts, "old")
        db.available.withLock { $0 = false }
        let result = await accounts.logout(.bilibili)
        XCTAssertEqual(result, .clearUnrecorded)
        db.available.withLock { $0 = true }
        let blocked = await accounts.authorization(.bilibili)
        XCTAssertNil(blocked)
        let retry = await accounts.logout(.bilibili)
        XCTAssertEqual(retry, .signedOut)
    }
}

extension SiteAccountTests {
    func testLoginExpiryUsesOnlyTheLiveMainCookieAndSurvivesOfflineRecheck() async throws {
        let vault = FixtureVault()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .unsupported })
        let deadline = Date().timeIntervalSince1970.rounded() + 7200
        let operation = await accounts.begin(.bilibili)
        let result = await accounts.complete(try XCTUnwrap(operation), cookies: [
            fixtureCookie("main", expires: deadline),
            fixtureCookie("auxiliary", name: "extra", expires: deadline - 3600)
        ])
        XCTAssertEqual(result, .saved)
        let reopened = SiteAccounts(vault: vault, verify: { _, _ in .offline })
        let offline = await reopened.recheck(.bilibili)
        XCTAssertEqual(offline, .unavailable)
        let date = await reopened.snapshot().sites[.bilibili]?.expiry
        XCTAssertEqual(date?.timeIntervalSince1970, deadline)
        let expired = SiteAccounts(vault: vault, verify: { _, _ in .expired })
        let state = await expired.recheck(.bilibili)
        XCTAssertEqual(state, .expired)
        let after = await expired.snapshot().sites[.bilibili]?.expiry
        XCTAssertNil(after)
        let next = await accounts.begin(.bilibili)
        let empty = SessionCookie(name: "SESSDATA", value: "", domain: "bilibili.com", path: "/unused",
                                  secure: true, hostOnly: false, expires: deadline)
        let saved = await accounts.complete(try XCTUnwrap(next), cookies: [fixtureCookie("undated"), empty])
        XCTAssertEqual(saved, .saved)
        let unknown = await accounts.snapshot().sites[.bilibili]?.expiry
        XCTAssertNil(unknown)
    }
}

extension SiteAccountTests {
    func testBackwardCompatibleVaultRecordDecodesWithoutNewFields() async throws {
        let vault = FixtureVault()
        let accountID = UUID()
        let legacyJSON = """
        {
          "site": "bilibili",
          "accountID": "\(accountID.uuidString)",
          "identity": "12345",
          "cookies": [
            {"name":"SESSDATA","value":"legacy-sess","domain":"bilibili.com","path":"/","secure":true,"hostOnly":false}
          ],
          "expired": false
        }
        """
        try vault.save(Data(legacyJSON.utf8), site: "bilibili")
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .unsupported })
        let status = await accounts.status(.bilibili)
        XCTAssertEqual(status, .pending)
        let auth = await accounts.authorization(.bilibili)
        XCTAssertEqual(auth?.accountID, accountID)
        XCTAssertEqual(auth?.cookies.first?.value, "legacy-sess")
        let source = await accounts.snapshot().sites[.bilibili]?.source
        XCTAssertNil(source)
        let refresh = await accounts.snapshot().sites[.bilibili]?.lastRefresh
        XCTAssertNil(refresh)
        let browser = await accounts.snapshot().sites[.bilibili]?.browserName
        XCTAssertNil(browser)
    }

    func testBilibiliAutoRefreshRotatesCookiesPreservesAccountIDAndRevokesOldGrant() async throws {
        let vault = FixtureVault()
        let revoked = OSAllocatedUnfairLock(initialState: [UUID]())
        let clock = OSAllocatedUnfairLock<Double>(initialState: 1_700_000_000)
        let transport = AccountMockTransport()
        let newMeta = BilibiliLoginMeta(loginType: "web", refreshToken: "refresh-token-v2")
        let newCookies = [
            fixtureCookie("rotated-sess", expires: 1_700_000_000 + 86_400 * 30),
            fixtureCookie("rotated-jct", name: "bili_jct")
        ]
        transport.state.withLock {
            $0.biliRefreshHandler = { cookies, meta, _ in
                XCTAssertEqual(cookies.first(where: { $0.name == "SESSDATA" })?.value, "initial-sess")
                XCTAssertEqual(meta?.refreshToken, "refresh-token-v1")
                return BilibiliRefreshResult(
                    state: .valid,
                    refreshed: true,
                    refreshStatus: "ok",
                    identity: "55555",
                    name: "Tester",
                    vip: true,
                    vipLabel: "大会员",
                    cookies: newCookies,
                    meta: newMeta
                )
            }
        }
        let accounts = SiteAccounts(
            vault: vault,
            verify: { _, _ in .valid(identity: "55555") },
            didRevoke: { _, version in revoked.withLock { $0.append(version) } },
            auth: transport,
            now: { clock.withLock { $0 } }
        )
        let rawOp = await accounts.begin(.bilibili)
        let op = try XCTUnwrap(rawOp)
        let saved = await accounts.complete(
            op,
            cookies: [fixtureCookie("initial-sess", expires: 1_700_000_000 + 7200), fixtureCookie("old-jct", name: "bili_jct")],
            source: .biliWeb,
            biliMeta: BilibiliLoginMeta(loginType: "web", refreshToken: "refresh-token-v1")
        )
        XCTAssertEqual(saved, .saved)
        let rawBefore = await accounts.authorization(.bilibili)
        let before = try XCTUnwrap(rawBefore)
        let soonBefore = await accounts.snapshot().sites[.bilibili]?.expiresSoon ?? false
        XCTAssertTrue(soonBefore)

        // Clicking recheck delegates to refreshBilibili when authTransport is present.
        let status = await accounts.recheck(.bilibili)
        XCTAssertEqual(status, .valid)
        let rawAfter = await accounts.authorization(.bilibili)
        let after = try XCTUnwrap(rawAfter)
        XCTAssertEqual(after.accountID, before.accountID)
        XCTAssertNotEqual(after.version, before.version)
        XCTAssertEqual(revoked.withLock { $0 }, [before.version])
        XCTAssertEqual(after.cookies.first?.value, "rotated-sess")
        let meta = await accounts.bilibiliMeta()
        XCTAssertEqual(meta, newMeta)
        let soonAfter = await accounts.snapshot().sites[.bilibili]?.expiresSoon ?? false
        XCTAssertFalse(soonAfter)
    }

    func testBilibiliRefreshOfflineKeepsSavedCookiesAndMarksUnavailable() async throws {
        let vault = FixtureVault()
        let clock = OSAllocatedUnfairLock<Double>(initialState: 1_700_000_000)
        let transport = AccountMockTransport()
        transport.state.withLock {
            $0.biliRefreshHandler = { cookies, meta, _ in
                BilibiliRefreshResult(
                    state: .offline, refreshed: false, refreshStatus: "failed",
                    identity: nil, name: nil, vip: false, vipLabel: nil, cookies: cookies, meta: meta
                )
            }
        }
        let accounts = SiteAccounts(
            vault: vault,
            verify: { _, _ in .valid(identity: "777") },
            auth: transport,
            now: { clock.withLock { $0 } }
        )
        let rawOp = await accounts.begin(.bilibili)
        let op = try XCTUnwrap(rawOp)
        _ = await accounts.complete(op, cookies: [fixtureCookie("keep-me", expires: 1_700_000_000 + 86_400)], source: .biliTv)
        let offline = await accounts.refreshBilibili(force: false)
        XCTAssertEqual(offline, .unavailable)
        let auth = await accounts.authorization(.bilibili)
        XCTAssertEqual(auth?.cookies.first?.value, "keep-me")
    }

    func testChromeTwentyMinuteSilentRefreshRespectsIntervalBusyAndSafetyRules() async throws {
        let vault = FixtureVault()
        let profileRoot = URL.temporaryDirectory.appending(component: "browser-profile-" + UUID().uuidString)
        let revoked = OSAllocatedUnfairLock(initialState: [UUID]())
        let clock = OSAllocatedUnfairLock<Double>(initialState: 1_700_000_000)
        let transport = AccountMockTransport()
        let accounts = SiteAccounts(
            vault: vault,
            browserProfileRoot: profileRoot,
            verify: { _, _ in .unsupported },
            didRevoke: { _, version in revoked.withLock { $0.append(version) } },
            auth: transport,
            now: { clock.withLock { $0 } }
        )

        let rawOp = await accounts.begin(.douyin)
        let op = try XCTUnwrap(rawOp)
        let initial = fixtureCookie("douyin-v1", name: "sessionid", domain: "douyin.com")
        let saved = await accounts.complete(
            op,
            cookies: [initial],
            source: .chrome,
            browserName: "Chrome",
            browserReadAt: 1_700_000_000
        )
        XCTAssertEqual(saved, .saved)
        let rawFirstGrant = await accounts.authorization(.douyin)
        let firstGrant = try XCTUnwrap(rawFirstGrant)

        // 19m 59s -> skipped, no headless Chrome read.
        clock.withLock { $0 = 1_700_000_000 + 19 * 60 + 59 }
        let needsEarly = await accounts.needsBrowserRefresh(.douyin)
        XCTAssertFalse(needsEarly)
        let skipped = await accounts.refreshBrowserSites(force: false)
        XCTAssertFalse(skipped)
        XCTAssertEqual(transport.state.withLock { $0.browserReadCount }, 0)

        // 20m 01s with browser_running -> skipped without touching saved cookies.
        clock.withLock { $0 = 1_700_000_000 + 20 * 60 + 1 }
        let needsDue = await accounts.needsBrowserRefresh(.douyin)
        XCTAssertTrue(needsDue)
        transport.state.withLock {
            $0.browserReadHandler = { _, _, _ in
                BrowserReadResult(ok: false, error: "browser_running")
            }
        }
        let busyResult = await accounts.refreshBrowserSites(force: false)
        XCTAssertFalse(busyResult)
        let rawAfterBusy = await accounts.authorization(.douyin)
        let afterBusy = try XCTUnwrap(rawAfterBusy)
        XCTAssertEqual(afterBusy.version, firstGrant.version)
        XCTAssertEqual(afterBusy.cookies.first?.value, "douyin-v1")

        // Still due -> returns logged-out cookies (hasLogin=false): safety rule keeps old valid login, advances lastBrowserRead.
        transport.state.withLock {
            $0.browserReadHandler = { _, _, _ in
                BrowserReadResult(
                    ok: true,
                    browser: "Chrome",
                    sites: [.douyin: [fixtureCookie("anon", name: "ttwid", domain: "douyin.com")]],
                    hasLogin: [.douyin: false]
                )
            }
        }
        let loggedOutRead = await accounts.refreshBrowserSites(force: false)
        XCTAssertFalse(loggedOutRead)
        let rawPreserved = await accounts.authorization(.douyin)
        let preserved = try XCTUnwrap(rawPreserved)
        XCTAssertEqual(preserved.cookies.first?.value, "douyin-v1")
        let lastRefresh = await accounts.snapshot().sites[.douyin]?.lastRefresh
        XCTAssertEqual(lastRefresh?.timeIntervalSince1970, 1_700_000_000 + 20 * 60 + 1)

        // Another 20m 01s -> returns fresh cookies -> saves, preserves accountID, revokes old grant!
        clock.withLock { $0 = 1_700_000_000 + 40 * 60 + 2 }
        let fresh = fixtureCookie("douyin-v1", name: "sessionid", domain: "douyin.com", expires: 1_800_000_000)
        transport.state.withLock {
            $0.browserReadHandler = { _, _, _ in
                BrowserReadResult(
                    ok: true,
                    browser: "Chrome",
                    sites: [.douyin: [fresh]],
                    hasLogin: [.douyin: true]
                )
            }
        }
        let refreshed = await accounts.refreshBrowserSites(force: false)
        XCTAssertTrue(refreshed)
        let rawSecondGrant = await accounts.authorization(.douyin)
        let secondGrant = try XCTUnwrap(rawSecondGrant)
        XCTAssertEqual(secondGrant.accountID, firstGrant.accountID)
        XCTAssertNotEqual(secondGrant.version, firstGrant.version)
        XCTAssertEqual(revoked.withLock { $0 }, [firstGrant.version])
        XCTAssertEqual(secondGrant.cookies.first?.value, "douyin-v1")
        XCTAssertEqual(secondGrant.cookies.first?.expires, 1_800_000_000)
    }

    func testUnverifiedBrowserAccountChangeDetachesOldJobs() async throws {
        for verification in [AccountVerification.unsupported, .valid(identity: nil), .valid(identity: "new")] {
            let transport = AccountMockTransport()
            let accounts = SiteAccounts(vault: FixtureVault(), browserProfileRoot: URL.temporaryDirectory,
                verify: { _, cookies in cookies.first?.value == "before" ? .unsupported : verification },
                auth: transport)
            let started = await accounts.begin(.douyin)
            let op = try XCTUnwrap(started)
            let original = fixtureCookie("before", name: "sessionid", domain: "douyin.com")
            _ = await accounts.complete(op, cookies: [original], source: .chrome)
            let before = await accounts.authorization(.douyin)
            transport.state.withLock {
                $0.browserReadHandler = { _, _, _ in
                    BrowserReadResult(ok: true, browser: "Chrome",
                        sites: [.douyin: [fixtureCookie("after", name: "sessionid", domain: "douyin.com")]],
                        hasLogin: [.douyin: true])
                }
            }
            let refreshed = await accounts.refreshBrowserSites(force: true)
            XCTAssertTrue(refreshed)
            let after = await accounts.authorization(.douyin)
            XCTAssertNotEqual(try XCTUnwrap(before).accountID, try XCTUnwrap(after).accountID)
            XCTAssertNotEqual(before?.version, after?.version)
        }
    }

    @MainActor
    func testBrowserLaunchRequiresDurableSuspensionAndCurrentOperation() async throws {
        let vault = FixtureVault()
        let transport = AccountMockTransport()
        let accounts = SiteAccounts(vault: vault, browserProfileRoot: URL.temporaryDirectory,
                                    verify: { _, _ in .unsupported }, auth: transport)
        let started = await accounts.begin(.douyin)
        let op = try XCTUnwrap(started)
        let cookie = fixtureCookie("first", name: "sessionid", domain: "douyin.com")
        _ = await accounts.complete(op, cookies: [cookie], source: .chrome)
        vault.blocked.withLock { _ = $0.insert("douyin") }
        let login = WebLogin(accounts: accounts, site: .douyin, auth: transport,
                             profileRoot: URL.temporaryDirectory, pollPause: { try await Task.sleep(for: .seconds(60)) })
        await login.start()
        XCTAssertEqual(login.state, .failed)
        XCTAssertEqual(transport.state.withLock { $0.openCount }, 0)
        vault.blocked.withLock { $0.removeAll() }
        let cancelled = Task { @MainActor in await login.reopen() }
        cancelled.cancel()
        await cancelled.value
        XCTAssertEqual(login.state, .failed)
        XCTAssertEqual(transport.state.withLock { $0.openCount }, 0)
        await login.reopen()
        XCTAssertEqual(login.state, .waitingForBrowser)
        await accounts.lock()
        await login.reopen()
        XCTAssertEqual(login.state, .failed)
        XCTAssertEqual(transport.state.withLock { $0.openCount }, 1)
        await login.cancel()
    }

    func testLogoutAfterImportAlsoChecksIsolatedProfiles() async throws {
        let transport = AccountMockTransport()
        let accounts = SiteAccounts(vault: FixtureVault(), browserProfileRoot: URL.temporaryDirectory,
                                    verify: { _, _ in .unsupported }, auth: transport)
        let started = await accounts.begin(.douyin)
        let op = try XCTUnwrap(started)
        _ = await accounts.complete(op, cookies: [fixtureCookie("import", name: "sessionid", domain: "douyin.com")])
        transport.state.withLock { $0.browserLogoutResult = false }
        let status = await accounts.logout(.douyin)
        XCTAssertNotEqual(status, .signedOut)
        let calls = transport.state.withLock { $0.browserLogoutCalls }
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls.first?.1, .douyin)
        XCTAssertNil(calls.first?.2)
    }

    func testLogoutAndResetCleanExternalBilibiliAndBrowserState() async throws {
        let root = URL.temporaryDirectory.resolvingSymlinksInPath().appending(component: UUID().uuidString)
        let directory = root.appending(component: "accounts")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: root) }

        let transport = AccountMockTransport()
        let accounts = SiteAccounts(directory: directory, verify: { _, _ in .unsupported }, auth: transport)
        let phrase = "synthetic-reset-passphrase"
        try await accounts.create(passphrase: phrase, confirmation: phrase)

        let rawBiliOp = await accounts.begin(.bilibili)
        let biliOp = try XCTUnwrap(rawBiliOp)
        _ = await accounts.complete(biliOp, cookies: [fixtureCookie("bili-cookie"), fixtureCookie("csrf", name: "bili_jct")], source: .biliWeb)
        let rawXOp = await accounts.begin(.x)
        let xOp = try XCTUnwrap(rawXOp)
        _ = await accounts.complete(xOp, cookies: [fixtureCookie("x-token", name: "auth_token", domain: "x.com")], source: .chrome, browserName: "Chrome")

        let biliOut = await accounts.logout(.bilibili)
        XCTAssertEqual(biliOut, .signedOut)
        XCTAssertEqual(transport.state.withLock { $0.biliLogoutCalls.count }, 1)

        let xOut = await accounts.logout(.x)
        XCTAssertEqual(xOut, .signedOut)
        let browserLogouts = transport.state.withLock { $0.browserLogoutCalls }
        XCTAssertEqual(browserLogouts.count, 1)
        XCTAssertEqual(browserLogouts.first?.1, .x)
        XCTAssertNil(browserLogouts.first?.2)
        XCTAssertEqual(browserLogouts.first?.0, directory.appendingPathComponent("browser", isDirectory: true))

        try await accounts.reset()
        let clears = transport.state.withLock { $0.browserClearCalls }
        XCTAssertEqual(clears, [directory.appendingPathComponent("browser", isDirectory: true)])
    }

    @MainActor
    func testCancelledChromeReloginSuspendsSilentRefreshUntilConfirmed() async throws {
        let vault = FixtureVault()
        let profileRoot = URL.temporaryDirectory.appending(component: "suspend-refresh-" + UUID().uuidString)
        let revoked = OSAllocatedUnfairLock(initialState: [UUID]())
        let clock = OSAllocatedUnfairLock<Double>(initialState: 1_700_000_000)
        let transport = AccountMockTransport()
        let xhsIdentity = OSAllocatedUnfairLock<String?>(initialState: "xhs-user-A")
        let accounts = SiteAccounts(
            vault: vault,
            browserProfileRoot: profileRoot,
            verify: { site, _ in
                if site == .xiaohongshu { return .valid(identity: xhsIdentity.withLock { $0 }) }
                return .unsupported
            },
            didRevoke: { _, version in revoked.withLock { $0.append(version) } },
            auth: transport,
            now: { clock.withLock { $0 } }
        )

        // Save Account A via Chrome.
        let rawOpA = await accounts.begin(.douyin)
        let opA = try XCTUnwrap(rawOpA)
        let savedA = await accounts.complete(
            opA,
            cookies: [fixtureCookie("account-A", name: "sessionid", domain: "douyin.com")],
            source: .chrome,
            browserName: "Chrome",
            browserReadAt: 1_700_000_000
        )
        XCTAssertEqual(savedA, .saved)
        let rawGrantA = await accounts.authorization(.douyin)
        let grantA = try XCTUnwrap(rawGrantA)
        let initiallySuspended = await accounts.snapshot().sites[.douyin]?.suspended ?? false
        XCTAssertFalse(initiallySuspended)

        // Start a Chrome re-login (e.g. user logs into Account B in Chrome) then Cancel.
        let relogin = WebLogin(
            accounts: accounts,
            site: .douyin,
            auth: transport,
            profileRoot: profileRoot,
            pollPause: { try await Task.sleep(for: .seconds(60)) },
            now: { clock.withLock { $0 } }
        )
        await relogin.start()
        XCTAssertEqual(relogin.state, .waitingForBrowser)
        await relogin.cancel()
        XCTAssertEqual(relogin.state, .closed)

        let suspendedAfterCancel = await accounts.snapshot().sites[.douyin]?.suspended ?? false
        XCTAssertTrue(suspendedAfterCancel)

        // Even 25 minutes later (and even with force=true), silent refresh must skip Douyin and keep Account A!
        clock.withLock { $0 = 1_700_000_000 + 25 * 60 }
        transport.state.withLock {
            $0.browserReadHandler = { _, _, _ in
                BrowserReadResult(
                    ok: true,
                    browser: "Chrome",
                    sites: [.douyin: [fixtureCookie("account-B", name: "sessionid", domain: "douyin.com")]],
                    hasLogin: [.douyin: true]
                )
            }
        }
        let needsWhileSuspended = await accounts.needsBrowserRefresh(.douyin)
        XCTAssertFalse(needsWhileSuspended)
        let refreshedWhileSuspended = await accounts.refreshBrowserSites(force: true)
        XCTAssertFalse(refreshedWhileSuspended)
        XCTAssertEqual(transport.state.withLock { $0.browserReadCount }, 0)
        let rawPreservedA = await accounts.authorization(.douyin)
        let preservedA = try XCTUnwrap(rawPreservedA)
        XCTAssertEqual(preservedA.accountID, grantA.accountID)
        XCTAssertEqual(preservedA.cookies.first?.value, "account-A")

        // Suspension persists across SiteAccounts reopen (same vault).
        let reopened = SiteAccounts(
            vault: vault,
            browserProfileRoot: profileRoot,
            verify: { _, _ in .unsupported },
            auth: transport,
            now: { clock.withLock { $0 } }
        )
        let reopenedSuspended = await reopened.snapshot().sites[.douyin]?.suspended ?? false
        XCTAssertTrue(reopenedSuspended)

        // Explicit confirmation via WebLogin clears suspension and resumes silent refresh.
        let confirmRelogin = WebLogin(
            accounts: accounts,
            site: .douyin,
            auth: transport,
            profileRoot: profileRoot,
            pollPause: { try await Task.sleep(for: .seconds(60)) },
            now: { clock.withLock { $0 } }
        )
        await confirmRelogin.start()
        let changeB = await confirmRelogin.confirm()
        XCTAssertEqual(changeB, .saved)
        let suspendedAfterConfirm = await accounts.snapshot().sites[.douyin]?.suspended ?? false
        XCTAssertFalse(suspendedAfterConfirm)

        clock.withLock { $0 = 1_700_000_000 + 50 * 60 }
        let needsAfterConfirm = await accounts.needsBrowserRefresh(.douyin)
        XCTAssertTrue(needsAfterConfirm)

        // Also verify identity switch during silent refresh rotates accountID and revokes old grant when verifier provides identity.
        let rawXhsOp = await accounts.begin(.xiaohongshu)
        let xhsOp = try XCTUnwrap(rawXhsOp)
        _ = await accounts.complete(
            xhsOp,
            cookies: [fixtureCookie("xhs-A", name: "web_session", domain: "xiaohongshu.com")],
            source: .chrome,
            browserName: "Chrome",
            browserReadAt: 1_700_000_000
        )
        let rawXhsGrantA = await accounts.authorization(.xiaohongshu)
        let xhsGrantA = try XCTUnwrap(rawXhsGrantA)
        xhsIdentity.withLock { $0 = "xhs-user-B" }
        transport.state.withLock {
            $0.browserReadHandler = { _, _, _ in
                BrowserReadResult(
                    ok: true,
                    browser: "Chrome",
                    sites: [.xiaohongshu: [fixtureCookie("xhs-B", name: "web_session", domain: "xiaohongshu.com")]],
                    hasLogin: [.xiaohongshu: true]
                )
            }
        }
        let refreshedXhs = await accounts.refreshBrowserSites(force: true)
        XCTAssertTrue(refreshedXhs)
        let rawXhsGrantB = await accounts.authorization(.xiaohongshu)
        let xhsGrantB = try XCTUnwrap(rawXhsGrantB)
        XCTAssertNotEqual(xhsGrantB.accountID, xhsGrantA.accountID)
        XCTAssertTrue(revoked.withLock { $0.contains(xhsGrantA.version) })
    }

    func testLogoutAndResetReportResidualFailureWhenBrowserCleanupFails() async throws {
        let root = URL.temporaryDirectory.resolvingSymlinksInPath().appending(component: UUID().uuidString)
        let directory = root.appending(component: "accounts")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: root) }

        let transport = AccountMockTransport()
        let accounts = SiteAccounts(directory: directory, verify: { _, _ in .unsupported }, auth: transport)
        let phrase = "synthetic-residual-passphrase"
        try await accounts.create(passphrase: phrase, confirmation: phrase)

        let rawXOp = await accounts.begin(.x)
        let xOp = try XCTUnwrap(rawXOp)
        _ = await accounts.complete(
            xOp,
            cookies: [fixtureCookie("x-edge-tok", name: "auth_token", domain: "x.com")],
            source: .chrome,
            browserName: "Edge",
            browserReadAt: 1_700_000_000
        )

        // refreshBrowserSites must pass saved browserName ("Edge") to readBrowserCookies.
        transport.state.withLock {
            $0.browserReadHandler = { _, _, _ in
                BrowserReadResult(
                    ok: true,
                    browser: "Edge",
                    sites: [.x: [fixtureCookie("x-edge-tok-2", name: "auth_token", domain: "x.com")]],
                    hasLogin: [.x: true]
                )
            }
        }
        let didRefresh = await accounts.refreshBrowserSites(force: true)
        XCTAssertTrue(didRefresh)
        XCTAssertEqual(transport.state.withLock { $0.browserReadBrowsers }, ["Edge"])

        // When logoutBrowserSite fails (e.g. browser_running), logout must report .clearFailed, NOT .signedOut!
        transport.state.withLock { $0.browserLogoutResult = false }
        let failedLogout = await accounts.logout(.x)
        XCTAssertEqual(failedLogout, .clearFailed)
        let statusAfterFail = await accounts.status(.x)
        XCTAssertEqual(statusAfterFail, .clearFailed)
        let firstCall = try XCTUnwrap(transport.state.withLock { $0.browserLogoutCalls.first })
        XCTAssertEqual(firstCall.1, .x)
        XCTAssertNil(firstCall.2)

        // Retry after closing browser succeeds (passes browser: nil so Python cleans all used browser profiles).
        transport.state.withLock { $0.browserLogoutResult = true }
        let retriedLogout = await accounts.logout(.x)
        XCTAssertEqual(retriedLogout, .signedOut)
        let calls = transport.state.withLock { $0.browserLogoutCalls }
        XCTAssertEqual(calls.count, 2)
        XCTAssertNil(calls[1].2)

        // When clearBrowserProfiles fails, reset() must throw CredentialVaultError.clearFailed instead of silent success.
        transport.state.withLock { $0.browserClearResult = false }
        do {
            try await accounts.reset()
            XCTFail("Expected reset() to throw when browser profile cleanup fails")
        } catch let error as CredentialVaultError {
            XCTAssertEqual(error, .clearFailed)
        }

        // Retrying reset() once browser closes succeeds cleanly.
        transport.state.withLock { $0.browserClearResult = true }
        try await accounts.reset()
        let lockStateAfterReset = await accounts.lockState
        XCTAssertEqual(lockStateAfterReset, .empty)
    }

    func testBilibiliRefreshSavesRotatedCredentialsWhenPostRefreshNavIsOffline() async throws {
        let vault = FixtureVault()
        let revoked = OSAllocatedUnfairLock(initialState: [UUID]())
        let clock = OSAllocatedUnfairLock<Double>(initialState: 1_700_000_000)
        let transport = AccountMockTransport()
        let rotatedMeta = BilibiliLoginMeta(loginType: "web", refreshToken: "refresh-token-v2")
        let rotatedCookies = [
            fixtureCookie("rotated-sess-offline", expires: 1_700_000_000 + 86_400 * 30),
            fixtureCookie("rotated-jct-offline", name: "bili_jct")
        ]
        transport.state.withLock {
            $0.biliRefreshHandler = { _, _, _ in
                BilibiliRefreshResult(
                    state: .offline,
                    refreshed: true,
                    refreshStatus: "ok",
                    identity: nil,
                    name: nil,
                    vip: false,
                    vipLabel: nil,
                    cookies: rotatedCookies,
                    meta: rotatedMeta
                )
            }
        }
        let accounts = SiteAccounts(
            vault: vault,
            verify: { _, _ in .valid(identity: "55555") },
            didRevoke: { _, version in revoked.withLock { $0.append(version) } },
            auth: transport,
            now: { clock.withLock { $0 } }
        )
        let rawOp = await accounts.begin(.bilibili)
        let op = try XCTUnwrap(rawOp)
        let saved = await accounts.complete(
            op,
            cookies: [fixtureCookie("initial-sess", expires: 1_700_000_000 + 7200), fixtureCookie("old-jct", name: "bili_jct")],
            source: .biliWeb,
            biliMeta: BilibiliLoginMeta(loginType: "web", refreshToken: "refresh-token-v1")
        )
        XCTAssertEqual(saved, .saved)
        let rawBefore = await accounts.authorization(.bilibili)
        let before = try XCTUnwrap(rawBefore)

        let status = await accounts.refreshBilibili(force: false)
        XCTAssertEqual(status, .unavailable)
        let rawAfter = await accounts.authorization(.bilibili)
        let after = try XCTUnwrap(rawAfter)
        XCTAssertEqual(after.accountID, before.accountID)
        XCTAssertNotEqual(after.version, before.version)
        XCTAssertEqual(revoked.withLock { $0 }, [before.version])
        XCTAssertEqual(after.cookies.first?.value, "rotated-sess-offline")
        let meta = await accounts.bilibiliMeta()
        XCTAssertEqual(meta, rotatedMeta)
    }

    func testBackgroundBilibiliRefreshDoesNotInterruptActiveQrScan() async throws {
        let vault = FixtureVault()
        let transport = AccountMockTransport()
        let accounts = SiteAccounts(
            vault: vault,
            verify: { _, _ in .valid(identity: "88888") },
            auth: transport
        )
        let rawInitialOp = await accounts.begin(.bilibili)
        let initialOp = try XCTUnwrap(rawInitialOp)
        _ = await accounts.complete(initialOp, cookies: [fixtureCookie("old-sess")], source: .biliWeb)

        // Start an interactive QR scan operation.
        let rawQrOp = await accounts.begin(.bilibili)
        let qrOp = try XCTUnwrap(rawQrOp)

        // Background (non-forced) refresh must NOT steal or cancel the active QR operation.
        _ = await accounts.refreshBilibili(force: false)
        XCTAssertEqual(transport.state.withLock { $0.biliRefreshCount }, 0)

        let qrResult = await accounts.complete(qrOp, cookies: [fixtureCookie("new-qr-sess")], source: .biliTv)
        XCTAssertEqual(qrResult, .saved)
        let rawAfter = await accounts.authorization(.bilibili)
        let after = try XCTUnwrap(rawAfter)
        XCTAssertEqual(after.cookies.first?.value, "new-qr-sess")
    }
}

extension SiteAccountTests {
    func testDisplaySnapshotReadsOnceAndIsolatesCorruptSite() async throws {
        let vault = FixtureVault()
        let accounts = SiteAccounts(vault: vault, verify: { _, _ in .unsupported })
        let op = await accounts.begin(.douyin)
        let value = fixtureCookie("fictional", name: "sessionid", domain: "douyin.com")
        let saved = await accounts.complete(try XCTUnwrap(op), cookies: [value], source: .chrome,
                                            browserName: "Edge", browserReadAt: 100)
        XCTAssertEqual(saved, .saved)
        vault.values.withLock { $0["x"] = Data([0]) }
        vault.reads.withLock { $0 = 0 }
        let info = await accounts.snapshot()
        XCTAssertEqual(vault.reads.withLock { $0 }, 1)
        XCTAssertEqual(info.sites[.douyin]?.status, .pending)
        XCTAssertEqual(info.sites[.douyin]?.browserName, "Edge")
        XCTAssertEqual(info.sites[.x]?.status, .unavailable)
        XCTAssertEqual(info.sites[.bilibili]?.status, .signedOut)
        vault.available.withLock { $0 = false }
        let locked = await accounts.snapshot()
        XCTAssertTrue(locked.sites.isEmpty)
        XCTAssertEqual(vault.reads.withLock { $0 }, 1)
    }
}
