import Foundation
import XCTest
@testable import LiveSession

final class CookieImportTests: XCTestCase {
    let folder = URL.temporaryDirectory.appending(component: UUID().uuidString)
    var file: URL { folder.appending(component: "selected.txt") }
    var accounts: SiteAccounts { SiteAccounts(vault: FixtureVault(), verify: { _, _ in .unsupported }) }

    override func setUpWithError() throws {
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
    }

    override func tearDownWithError() throws { try FileManager.default.removeItem(at: folder) }

    private let sample = [
        "\u{feff}# Netscape HTTP Cookie File",
        "#HttpOnly_.bilibili.com\tTRUE\t/video/\tTRUE\t4102444800\tSESSDATA\tfiction",
        "www.douyin.com\tFALSE\t/\tFALSE\t0\tsessionid\tother",
        ".xiaohongshu.com\tTRUE\t/\tTRUE\t1\tweb_session\told",
        ".rednote.com\tTRUE\t/\tTRUE\t0\tweb_session\talias",
        ".xhslink.cn\tTRUE\t/\tTRUE\t0\tweb_session\talias",
        ".x.com\tTRUE\t/\tTRUE\t0\tauth_token\tx-test",
        "fakebilibili.com\tFALSE\t/\tTRUE\t0\tSESSDATA\tunrelated"
    ].joined(separator: "\r\n")

    func testPreviewRestrictsSitesAndOnlyConfirmedCookiesSurviveRestart() async throws {
        let directory = folder.appending(component: "accounts")
        let accounts = SiteAccounts(directory: directory)
        let phrase = "temporary sample passphrase"
        try await accounts.create(passphrase: phrase, confirmation: phrase)
        try Data(sample.utf8).write(to: file)
        let preview = try await accounts.preview(file: file)
        XCTAssertEqual(preview.sites, [.bilibili, .douyin, .x])
        XCTAssertEqual(preview.expires[.bilibili], Date(timeIntervalSince1970: 4102444800))
        XCTAssertNil(preview.expires[.douyin])
        XCTAssertFalse(String(reflecting: preview).contains("fiction"))
        let results = await accounts.confirm(preview, sites: [.bilibili, .douyin])
        XCTAssertEqual(results, [.bilibili: .saved, .douyin: .saved])
        let reopened = SiteAccounts(directory: directory)
        try await reopened.unlock(passphrase: phrase)
        let bili = await reopened.authorization(.bilibili)
        XCTAssertEqual(bili?.cookies, [SessionCookie(name: "SESSDATA", value: "fiction", domain: "bilibili.com",
                                                      path: "/video/", secure: true, hostOnly: false, expires: 4102444800)])
        let douyin = await reopened.authorization(.douyin)
        XCTAssertEqual(douyin?.cookies.first?.hostOnly, true)
        XCTAssertEqual(douyin?.cookies.first?.secure, false)
        let untouched = await reopened.status(.x)
        XCTAssertEqual(untouched, .signedOut)
        XCTAssertEqual(try Data(contentsOf: file), Data(sample.utf8))
        let contents = try FileManager.default.contentsOfDirectory(atPath: directory.path)
        XCTAssertEqual(contents.count, 1)
        let bytes = try Data(contentsOf: directory.appending(component: try XCTUnwrap(contents.first)))
        XCTAssertNil(bytes.range(of: Data("fiction".utf8)))
    }

    func testTamperedMalformedAndUnavailableImportsHaveNoSideEffects() async throws {
        let a = accounts
        for (value, expected) in [
            ("", CookieImportError.noUsableAccounts),
            ("# comments only", .noUsableAccounts),
            ("x.com\tFALSE\t/\tTRUE\t0\tct0\taux", .noUsableAccounts),
            ("x.com\tFALSE\t/\tTRUE\t1\tauth_token\told", .noUsableAccounts),
            ("x.com\tFALSE\t/\tTRUE\tbad\tauth_token\tkey", .malformed),
            ("x.com\tFALSE\t/\tmaybe\t0\tauth_token\tkey", .malformed),
            ("x.com\tFALSE\tbad\tTRUE\t0\tauth_token\tkey", .malformed),
            ("x.com\tFALSE\t/\tTRUE\t0\tauth_token\tkey;more", .malformed),
            (sample + "\nbroken", .malformed)
        ] {
            try Data(value.utf8).write(to: file)
            do { _ = try await a.preview(file: file); XCTFail() }
            catch { XCTAssertEqual(error as? CookieImportError, expected) }
        }
        let unavailable = SiteAccounts()
        do { _ = try await unavailable.preview(file: file); XCTFail() }
        catch { XCTAssertEqual(error as? CookieImportError, .unavailable) }
        do { _ = try await a.preview(file: folder); XCTFail() }
        catch { XCTAssertEqual(error as? CookieImportError, .unreadable) }
        let status = await a.status(.bilibili)
        XCTAssertEqual(status, .signedOut)
    }

    func testCancelLogoutAndReplacedPreviewsCannotRestoreCredentials() async throws {
        let a = accounts
        try Data(sample.utf8).write(to: file)
        let stale = try await a.preview(file: file)
        let second = try await a.preview(file: file)
        let old = await a.confirm(stale, sites: [.bilibili])
        XCTAssertEqual(old, [.bilibili: .stale])
        await a.cancel(second)
        let cancelled = await a.confirm(second, sites: [.bilibili])
        XCTAssertEqual(cancelled, [.bilibili: .stale])
        let third = try await a.preview(file: file)
        _ = await a.logout(.bilibili)
        let after = await a.confirm(third, sites: [.bilibili, .douyin])
        XCTAssertEqual(after, [.bilibili: .stale, .douyin: .saved])
        let status = await a.status(.bilibili)
        XCTAssertEqual(status, .signedOut)
    }

    func testOfflineExpiredAndFailedWritesRetainOldCredentialsPerSite() async throws {
        let db = FixtureVault()
        try Data(sample.utf8).write(to: file)
        let first = SiteAccounts(vault: db, verify: { _, _ in .unsupported })
        let preview = try await first.preview(file: file)
        _ = await first.confirm(preview, sites: Set(preview.sites))
        let old = db.values.withLock { $0 }
        db.blocked.withLock { _ = $0.insert("x") }
        let second = SiteAccounts(vault: db, verify: { site, _ in
            if site == .bilibili { return .offline }
            if site == .douyin { return .expired }
            return .unsupported
        })
        let update = try await second.preview(file: file)
        let outcomes = await second.confirm(update, sites: Set(update.sites))
        XCTAssertEqual(outcomes, [.bilibili: .unavailable, .douyin: .invalid, .x: .unavailable])
        XCTAssertTrue(db.values.withLock { $0 == old })
    }
}

extension CookieImportTests {
    func testDuplicateKeysAndOverLimitSessionsAreNotOfferedToTheEngine() {
        let key = fixtureCookie("token")
        XCTAssertNil(AccountSite.bilibili.usable([key, key], now: 0))
        let extra = (0..<256).map { fixtureCookie("aux", name: "aux-\($0)") }
        XCTAssertNil(AccountSite.bilibili.usable([key] + extra, now: 0))
        XCTAssertEqual(AccountSite.bilibili.usable([key] + extra.dropLast(), now: 0)?.count, 256)
    }
}

extension CookieImportTests {
    func testEncodedFrameBudgetIsEnforcedBeforeOverwritingAUsableLogin() async throws {
        let a = accounts
        let original = await a.begin(.bilibili)
        let saved = await a.complete(try XCTUnwrap(original), cookies: [fixtureCookie("valid")])
        XCTAssertEqual(saved, .saved)
        // JSON escapes each double quote, so raw size is comfortably below the frame limit.
        let escaped = String(repeating: "\"", count: 132000)
        let renewal = await a.begin(.bilibili)
        let invalid = await a.complete(try XCTUnwrap(renewal), cookies: [fixtureCookie(escaped)])
        XCTAssertEqual(invalid, .invalid)
        let value = await a.authorization(.bilibili)
        XCTAssertTrue(value?.cookies.first?.value == "valid")
    }
}
