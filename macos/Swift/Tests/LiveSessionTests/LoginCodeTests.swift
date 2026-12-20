import XCTest
@testable import LiveSession

@MainActor
final class LoginCodeTests: XCTestCase {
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
