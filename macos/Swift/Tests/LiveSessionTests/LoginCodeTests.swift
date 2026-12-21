import XCTest
@testable import LiveSession

@MainActor
final class LoginCodeTests: XCTestCase {
    private func response(_ url: String) throws -> Data {
        try JSONSerialization.data(withJSONObject: [
            "code": 0, "data": ["qrcode_key": "fixture_01", "url": url]
        ])
    }

    func testAccountScanPageShowsCodeAndPollsMatchingChallenge() async throws {
        let url = "https://account.bilibili.com/h5/account-h5/auth/scan-web" +
            "?navhide=1&qrcode_key=fixture_01&from=main-fe-header"
        let data = try response(url)
        let challenge = try LoginService.challenge(from: data)
        XCTAssertEqual(challenge.payload, url)
        let accounts = SiteAccounts(vault: FixtureVault(), verify: { _, _ in .unsupported })
        weak var displayed: LoginCode?
        var polled = false
        let flow = LoginCode(accounts: accounts, generate: { try LoginService.challenge(from: data) },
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
        XCTAssertEqual(try LoginService.challenge(from: response(legacy)).payload, legacy)
        let rejected = [
            "http://" + host + route + query, "https://" + host + ".invalid" + route + query,
            "https://name@" + host + route + query, "https://" + host + ":443" + route + query,
            "https://www.bilibili.com" + route + query, "https://" + host + "/other" + query,
            page + "/next" + query, page + query + "#fragment", page, page + "?qrcode_key=wrong",
            page + query + "&qrcode_key=fixture_01", page + query + "&qrcode_key=other",
            legacy + "&qrcode_key=other"
        ]
        for (index, invalid) in rejected.enumerated() {
            XCTAssertThrowsError(try LoginService.challenge(from: response(invalid)), "case \(index)")
        }
    }

    func testRejectedChallengeStopsBeforePollingOrSaving() async throws {
        let store = FixtureVault()
        let accounts = SiteAccounts(vault: store, verify: { _, _ in .unsupported })
        let data = try response("https://account.bilibili.com/unexpected?qrcode_key=fixture_01")
        let flow = LoginCode(accounts: accounts, generate: { try LoginService.challenge(from: data) },
                             poll: { _ in XCTFail("unexpected poll"); return .expired }, pause: {})
        await flow.start().value
        XCTAssertEqual(flow.phase, .requestFailed)
        XCTAssertNil(flow.image)
        XCTAssertTrue(store.values.withLock { $0.isEmpty })
    }

    func testConfirmedCodeSavesOnlyAfterScan() async throws {
        let store = FixtureVault()
        let accounts = SiteAccounts(vault: store, verify: { _, _ in .valid(identity: "fixture") })
        var polls = 0
        let flow = LoginCode(accounts: accounts, generate: { LoginChallenge(key: "test", payload: "TEST") },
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
        let flow = LoginCode(accounts: accounts, generate: { LoginChallenge(key: "test", payload: "TEST") },
                             poll: { _ in XCTFail("poll after deadline"); return .waiting },
                             pause: { now += .seconds(180) }, now: { now })
        await flow.start().value
        XCTAssertEqual(flow.phase, .expired)
        XCTAssertNil(flow.image)
        var blocked: CheckedContinuation<LoginPoll, Never>?
        let pending = expectation(description: "poll pending")
        let other = LoginCode(accounts: accounts, generate: { LoginChallenge(key: "other", payload: "TEST") },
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
}
