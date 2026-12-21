import Foundation
import os
import XCTest
@testable import LiveSession

final class FixtureVault: CredentialVault, Sendable {
    let available = OSAllocatedUnfairLock(initialState: true)
    var protection: CredentialProtection { available.withLock { $0 ? .available : .unavailable } }
    let values = OSAllocatedUnfairLock(initialState: [String: Data]())
    let blocked = OSAllocatedUnfairLock(initialState: Set<String>())

    func read(site: String) throws -> Data? { values.withLock { $0[site] } }

    func save(_ data: Data, site: String) throws {
        if blocked.withLock({ $0.contains(site) }) { throw CredentialVaultError.writeFailed }
        values.withLock { $0[site] = data }
    }

    func clear(site: String) throws {
        if blocked.withLock({ $0.contains(site) }) { throw CredentialVaultError.clearFailed }
        values.withLock { $0[site] = nil }
    }
}

func fixtureCookie(_ value: String, name: String = "SESSDATA", domain: String = "bilibili.com",
                   expires: Double? = nil) -> SessionCookie {
    SessionCookie(name: name, value: value, domain: domain, path: "/", secure: true, hostOnly: false, expires: expires)
}

final class SiteAccountTests: XCTestCase {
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
        let date = await reopened.loginExpiry(.bilibili)
        XCTAssertEqual(date?.timeIntervalSince1970, deadline)
        let expired = SiteAccounts(vault: vault, verify: { _, _ in .expired })
        let state = await expired.recheck(.bilibili)
        XCTAssertEqual(state, .expired)
        let after = await expired.loginExpiry(.bilibili)
        XCTAssertNil(after)
        let next = await accounts.begin(.bilibili)
        let empty = SessionCookie(name: "SESSDATA", value: "", domain: "bilibili.com", path: "/unused",
                                  secure: true, hostOnly: false, expires: deadline)
        let saved = await accounts.complete(try XCTUnwrap(next), cookies: [fixtureCookie("undated"), empty])
        XCTAssertEqual(saved, .saved)
        let unknown = await accounts.loginExpiry(.bilibili)
        XCTAssertNil(unknown)
    }
}
