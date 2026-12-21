import os
import XCTest
@testable import LiveSession

private final class StubQRSession: BilibiliQRSession, Sendable {
    struct State {
        var receivedSeed: [SessionCookie] = []
        var polls: [LoginPoll]
        var cancelled = false
    }
    let challenge: LoginChallenge
    let state: OSAllocatedUnfairLock<State>

    init(challenge: LoginChallenge, polls: [LoginPoll]) {
        self.challenge = challenge
        self.state = OSAllocatedUnfairLock(initialState: State(polls: polls))
    }

    func generate(existingCookies: [SessionCookie]) async throws -> LoginChallenge {
        state.withLock { $0.receivedSeed = existingCookies }
        return challenge
    }

    func poll() async throws -> LoginPoll {
        state.withLock { state in
            if state.polls.isEmpty { return .expired }
            return state.polls.removeFirst()
        }
    }

    func cancel() async {
        state.withLock { $0.cancelled = true }
    }
}

private final class StubQRTransport: AuthTransport, Sendable {
    let sessions: OSAllocatedUnfairLock<[(BilibiliLoginMode, StubQRSession)]>
    private let factory: @Sendable (BilibiliLoginMode) -> StubQRSession

    init(factory: @escaping @Sendable (BilibiliLoginMode) -> StubQRSession) {
        self.sessions = OSAllocatedUnfairLock(initialState: [])
        self.factory = factory
    }

    func startBilibiliQR(mode: BilibiliLoginMode) -> any BilibiliQRSession {
        let session = factory(mode)
        sessions.withLock { $0.append((mode, session)) }
        return session
    }

    func refreshBilibili(cookies: [SessionCookie], meta: BilibiliLoginMeta?, force: Bool) async -> BilibiliRefreshResult {
        BilibiliRefreshResult(
            state: .offline, refreshed: false, refreshStatus: "failed",
            identity: nil, name: nil, vip: false, vipLabel: nil, cookies: cookies, meta: meta
        )
    }

    func logoutBilibili(cookies: [SessionCookie]) async {}
    func browserInfo(profileRoot: URL) async -> BrowserInfo { BrowserInfo(available: false, browsers: [], selected: nil, used: false) }
    func openBrowser(profileRoot: URL, site: AccountSite) async -> BrowserOpenResult { BrowserOpenResult(ok: false) }
    func browserStatus(profileRoot: URL, browser: String?) async -> (running: Bool, pids: [Int32]) { (false, []) }
    func closeBrowser(profileRoot: URL, browser: String?) async -> Bool { true }
    func readBrowserCookies(profileRoot: URL, sites: [AccountSite], browser: String?) async -> BrowserReadResult { BrowserReadResult(ok: false) }
    func logoutBrowserSite(profileRoot: URL, site: AccountSite, browser: String?) async -> Bool { true }
    func clearBrowserProfiles(profileRoot: URL) async -> Bool { true }
    func hasVisibleWindow(pids: [Int32]) -> Bool { false }
}

@MainActor
final class LoginCodeTests: XCTestCase {
    func testAccountScanPageShowsCodeAndPollsMatchingChallenge() async throws {
        let url = "https://account.bilibili.com/h5/account-h5/auth/scan-web" +
            "?navhide=1&qrcode_key=fixture_01&from=main-fe-header"
        let challenge = try LoginService.validateChallenge(key: "fixture_01", payload: url, mode: .web)
        XCTAssertEqual(challenge.payload, url)
        let accounts = SiteAccounts(vault: FixtureVault(), verify: { _, _ in .unsupported })
        weak var displayed: LoginCode?
        var polled = false
        let flow = LoginCode(accounts: accounts, generate: { challenge },
                             poll: { key in
            polled = true
            XCTAssertEqual(key, "fixture_01")
            XCTAssertEqual(displayed?.phase, .waiting)
            XCTAssertNotNil(displayed?.image)
            return .expired
        }, pause: {})
        displayed = flow
        await flow.start().value
        XCTAssertTrue(polled)
        XCTAssertEqual(flow.phase, .expired)
        XCTAssertNil(flow.image)
    }

    func testScanPageRequiresTrustedDestinationAndOneMatchingKey() throws {
        let host = "account.bilibili.com"
        let route = "/h5/account-h5/auth/scan-web"
        let query = "?qrcode_key=fixture_01"
        let page = "https://" + host + route
        let legacy = "https://passport.bilibili.com/scan" + query
        XCTAssertEqual(try LoginService.validateChallenge(key: "fixture_01", payload: legacy, mode: .web).payload, legacy)
        let rejected = [
            "http://" + host + route + query, "https://" + host + ".invalid" + route + query,
            "https://name@" + host + route + query, "https://" + host + ":443" + route + query,
            "https://www.bilibili.com" + route + query, "https://" + host + "/other" + query,
            page + "/next" + query, page + query + "#fragment", page, page + "?qrcode_key=wrong",
            page + query + "&qrcode_key=fixture_01", page + query + "&qrcode_key=other",
            legacy + "&qrcode_key=other"
        ]
        for (index, invalid) in rejected.enumerated() {
            XCTAssertThrowsError(try LoginService.validateChallenge(key: "fixture_01", payload: invalid, mode: .web), "case \(index)")
        }
    }

    func testTvScanPageRequiresTrustedDestinationAndOneMatchingAuthCode() throws {
        let valid = [
            "https://passport.snm0516.aisee.tv/x/passport-tv-login/h5/qrcode/auth?auth_code=tv_code_1234",
            "https://passport.bilibili.com/x/passport-tv-login/h5/qrcode/auth?auth_code=tv_code_1234",
            "https://account.bilibili.com/h5/account-h5/auth/scan-tv?auth_code=tv_code_1234"
        ]
        for url in valid {
            let challenge = try LoginService.validateChallenge(key: "tv_code_1234", payload: url, mode: .tv)
            XCTAssertEqual(challenge.payload, url)
        }
        let rejected = [
            "http://passport.snm0516.aisee.tv/x/passport-tv-login/h5/qrcode/auth?auth_code=tv_code_1234",
            "https://evil.example/x/passport-tv-login/h5/qrcode/auth?auth_code=tv_code_1234",
            "https://passport.bilibili.com/x/passport-tv-login/h5/qrcode/auth?qrcode_key=tv_code_1234",
            "https://passport.bilibili.com/x/passport-tv-login/h5/qrcode/auth?auth_code=wrong_code",
            "https://passport.bilibili.com/x/passport-tv-login/h5/qrcode/auth?auth_code=tv_code_1234&auth_code=tv_code_1234",
            "https://account.bilibili.com/other?auth_code=tv_code_1234"
        ]
        for (index, invalid) in rejected.enumerated() {
            XCTAssertThrowsError(
                try LoginService.validateChallenge(key: "tv_code_1234", payload: invalid, mode: .tv),
                "case \(index)"
            )
        }
    }

    func testRejectedChallengeStopsBeforePollingOrSaving() async throws {
        let store = FixtureVault()
        let accounts = SiteAccounts(vault: store, verify: { _, _ in .unsupported })
        let challenge = LoginChallenge(key: "fixture_01", payload: "https://account.bilibili.com/unexpected?qrcode_key=fixture_01")
        let flow = LoginCode(accounts: accounts, generate: { challenge },
                             poll: { _ in XCTFail("unexpected poll"); return .expired }, pause: {})
        await flow.start().value
        XCTAssertEqual(flow.phase, .requestFailed)
        XCTAssertNil(flow.image)
        XCTAssertTrue(store.values.withLock { $0.isEmpty })
    }

    func testUntrustedQRFromSessionCannotReachDisplay() async {
        let accounts = SiteAccounts(vault: FixtureVault(), verify: { _, _ in .unsupported })
        let flow = LoginCode(accounts: accounts, generate: {
            LoginChallenge(key: "fixture_01", payload: "https://example.invalid/?qrcode_key=fixture_01")
        }, poll: { _ in XCTFail("invalid QR polled"); return .expired }, pause: {})
        await flow.start().value
        XCTAssertEqual(flow.phase, .requestFailed)
        XCTAssertNil(flow.image)
    }

    func testConfirmedCodeSavesOnlyAfterScan() async throws {
        let store = FixtureVault()
        let accounts = SiteAccounts(vault: store, verify: { _, _ in .valid(identity: "fixture") })
        var polls = 0
        let flow = LoginCode(accounts: accounts, generate: { fixtureCode },
                             poll: { _ in
            polls += 1
            return polls == 1 ? .scanned : .confirmed([fixtureCookie("fictional")])
        }, pause: {})
        await flow.start().value
        XCTAssertEqual(flow.phase, .saved)
        XCTAssertNil(flow.image)
        XCTAssertEqual(polls, 2)
        let reopened = SiteAccounts(vault: store, verify: { _, _ in .unsupported })
        let state = await reopened.status(.bilibili)
        XCTAssertEqual(state, .pending)
    }

    func testVirtualExpiryAndLateConfirmationAfterCancel() async throws {
        let store = FixtureVault()
        let accounts = SiteAccounts(vault: store, verify: { _, _ in .valid(identity: "fixture") })
        var now: Duration = .zero
        let flow = LoginCode(accounts: accounts, generate: { fixtureCode },
                             poll: { _ in XCTFail("poll after deadline"); return .waiting },
                             pause: { now += .seconds(180) }, now: { now })
        await flow.start().value
        XCTAssertEqual(flow.phase, .expired)
        XCTAssertNil(flow.image)
        var blocked: CheckedContinuation<LoginPoll, Never>?
        let pending = expectation(description: "poll pending")
        let other = LoginCode(accounts: accounts, generate: { fixtureCode },
                              poll: { _ in await withCheckedContinuation { blocked = $0; pending.fulfill() } },
                              pause: {})
        let attempt = other.start()
        await fulfillment(of: [pending], timeout: 3)
        other.cancel()
        blocked?.resume(returning: .confirmed([fixtureCookie("late")]))
        await attempt.value
        XCTAssertNil(other.image)
        XCTAssertTrue(store.values.withLock { $0.isEmpty })
    }

    func testTvQrLoginSavesMetadataAndPreservesFingerprintSeed() async throws {
        let store = FixtureVault()
        let tvMeta = BilibiliLoginMeta(
            loginType: "tv",
            refreshToken: nil,
            tvRefreshToken: "tv-refresh-fixture",
            tvExpiresAt: 4_102_444_800
        )
        let transport = StubQRTransport { mode in
            XCTAssertEqual(mode, .tv)
            return StubQRSession(
                challenge: LoginChallenge(
                    key: "tv_auth_code_01",
                    payload: "https://passport.snm0516.aisee.tv/x/passport-tv-login/h5/qrcode/auth?auth_code=tv_auth_code_01"
                ),
                polls: [
                    .scanned,
                    .confirmed([
                        fixtureCookie("tv-sessdata", expires: 4_102_444_800),
                        fixtureCookie("existing-buvid3", name: "buvid3"),
                        fixtureCookie("csrf-token", name: "bili_jct")
                    ], tvMeta)
                ]
            )
        }
        let accounts = SiteAccounts(vault: store, verify: { _, _ in .valid(identity: "10001") }, auth: transport)
        // Seed an earlier login containing buvid3/buvid4 + unrelated cookie.
        let rawSeedOp = await accounts.begin(.bilibili)
        let seedOp = try XCTUnwrap(rawSeedOp)
        let seeded = await accounts.complete(seedOp, cookies: [
            fixtureCookie("old-sess"),
            fixtureCookie("existing-buvid3", name: "buvid3"),
            fixtureCookie("existing-buvid4", name: "buvid4"),
            fixtureCookie("unrelated-token", name: "other")
        ])
        XCTAssertEqual(seeded, .saved)

        let flow = LoginCode(accounts: accounts, mode: .tv, auth: transport, pause: {})
        await flow.start().value
        XCTAssertEqual(flow.phase, .saved)
        XCTAssertEqual(flow.mode, .tv)
        let session = try XCTUnwrap(transport.sessions.withLock { $0.first?.1 })
        let seedNames = Set(session.state.withLock { $0.receivedSeed.map(\.name) })
        XCTAssertEqual(seedNames, ["buvid3", "buvid4"])
        let source = await accounts.snapshot().sites[.bilibili]?.source
        XCTAssertEqual(source, .biliTv)
        let savedMeta = await accounts.bilibiliMeta()
        XCTAssertEqual(savedMeta, tvMeta)
    }

    func testWebQrLoginSavesRefreshTokenAndMode() async throws {
        let store = FixtureVault()
        let webMeta = BilibiliLoginMeta(loginType: "web", refreshToken: "web-refresh-token-fixture")
        let transport = StubQRTransport { mode in
            XCTAssertEqual(mode, .web)
            return StubQRSession(
                challenge: LoginChallenge(
                    key: "web_qr_key_01",
                    payload: "https://passport.bilibili.com/x/passport-login/web/qrcode?qrcode_key=web_qr_key_01"
                ),
                polls: [
                    .waiting,
                    .confirmed([
                        fixtureCookie("web-sessdata", expires: 4_102_444_800),
                        fixtureCookie("web-jct", name: "bili_jct"),
                        fixtureCookie("web-buvid3", name: "buvid3")
                    ], webMeta)
                ]
            )
        }
        let accounts = SiteAccounts(vault: store, verify: { _, _ in .valid(identity: "20002") }, auth: transport)
        let flow = LoginCode(accounts: accounts, mode: .web, auth: transport, pause: {})
        await flow.start().value
        XCTAssertEqual(flow.phase, .saved)
        XCTAssertEqual(flow.mode, .web)
        let source = await accounts.snapshot().sites[.bilibili]?.source
        XCTAssertEqual(source, .biliWeb)
        let savedMeta = await accounts.bilibiliMeta()
        XCTAssertEqual(savedMeta, webMeta)
    }
}

let fixtureCode = LoginChallenge(key: "fixture_01", payload: "https://passport.bilibili.com/scan?qrcode_key=fixture_01")

@MainActor
private final class ScriptedQR: BilibiliQRSession {
    let challenge: LoginChallenge
    let next: (String) async throws -> LoginPoll

    init(_ challenge: LoginChallenge, next: @escaping (String) async throws -> LoginPoll) {
        self.challenge = challenge
        self.next = next
    }

    func generate(existingCookies: [SessionCookie]) async throws -> LoginChallenge { challenge }
    func poll() async throws -> LoginPoll { try await next(challenge.key) }
    func cancel() async {}
}

extension LoginCode {
    convenience init(accounts: SiteAccounts, generate: @escaping () -> LoginChallenge,
                     poll: @escaping (String) async throws -> LoginPoll,
                     pause: @escaping () async throws -> Void, now: (() -> Duration)? = nil) {
        self.init(accounts: accounts, mode: .web, makeSession: { ScriptedQR(generate(), next: poll) },
                  pause: pause, now: now)
    }
}
