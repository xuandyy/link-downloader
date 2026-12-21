import XCTest
@testable import LiveSession

extension WindowIntegrationTests {
    @MainActor
    func testPrivateChannelSelectsAuthorizedMediaThenRevokes() async throws {
        let session = try await launch(persistent: true, accessSample: true)
        let original = try await parse("member.html", in: session)
        XCTAssertEqual(original.item.title, "Public")
        let grant = AccountAuthorization(accountID: UUID(), version: UUID(), cookies: [
            SessionCookie(name: "fixture", value: "syntheticGrant_" + UUID().uuidString,
                          domain: "127.0.0.1", path: "/", secure: false, hostOnly: true, expires: nil)])
        let installed = await session.grants.install("loopback", grant)
        XCTAssertTrue(installed)
        session.begin(original.source, revision: grant.version)
        try await waitFor { !session.parsing }
        let member = try XCTUnwrap(session.cards.first)
        XCTAssertEqual(member.item.title, "Member", session.notice)
        XCTAssertNotEqual(member.item.formats.first?.label, original.item.formats.first?.label)
        session.download(member)
        try await waitFor { session.activeCount == 0 }
        let task = try XCTUnwrap(session.tasks.first)
        XCTAssertEqual(task.status, .delivered, task.message)
        XCTAssertEqual(try Data(contentsOf: URL(fileURLWithPath: XCTUnwrap(task.path))),
                       try Data(contentsOf: samples.appendingPathComponent("other.mp4")))
        session.grants.revoke("loopback", grant.version)
        session.clear()
        session.begin(member.source, revision: grant.version)
        try await waitFor { !session.parsing }
        XCTAssertEqual(session.notice, session.advice("access_expired"))
        XCTAssertTrue(session.cards.isEmpty)
        let anonymous = try await parse("member.html", in: session)
        XCTAssertEqual(anonymous.item.title, "Public")
        let repeated = await session.grants.install("loopback", grant)
        XCTAssertFalse(repeated)
    }
}

extension WindowIntegrationTests {
    @MainActor
    func testAccountsReopenLockedAndAnonymousWindowRemainsUsable() async throws {
        let first = try await launch(persistent: true)
        let phrase = UUID().uuidString
        let empty = await first.accounts.lockState
        XCTAssertEqual(empty, .empty)
        try await first.accounts.create(passphrase: phrase, confirmation: phrase)
        await first.refreshAccounts()
        XCTAssertTrue(first.accountsUnlocked)
        XCTAssertEqual(first.accountStates[.bilibili], .signedOut)
        await withCheckedContinuation { continuation in first.shutdown { continuation.resume() } }
        let second = try await connect(persistent: true)
        await second.refreshAccounts()
        XCTAssertFalse(second.accountsUnlocked)
        let locked = await second.accounts.lockState
        XCTAssertEqual(locked, .locked)
        let card = try await parse("clip.mp4", in: second)
        XCTAssertNil(card.revision)
        try await second.accounts.unlock(passphrase: phrase)
        await second.refreshAccounts()
        XCTAssertTrue(second.accountsUnlocked)
    }
}

extension WindowSessionTests {
    @MainActor
    func testOldPeerCannotResumeAccountJobAnonymously() async throws {
        let s = try await session("""
        if method == 'openLibrary':
            send(id=id, result=dict(version=1, naming='quality'))
        elif method == 'jobs':
            send(id=id, result=dict(items=[dict(jobId='job', taskId='attempt', title='作品', label='1080p',
                version=2, status='paused', directory=str(pathlib.Path.cwd()), accessSite='bilibili',
                directoryDevice=str(os.stat('.').st_dev), directoryInode=str(os.stat('.').st_ino), basename='文件名')]))
        else:
            raise AssertionError()
        """, persistent: true, scriptedJobs: true)
        try await waitFor { !s.tasks.isEmpty }
        let record = try XCTUnwrap(s.tasks.first)
        s.resume(record)
        XCTAssertEqual(s.activeCount, 0)
        XCTAssertEqual(s.tasks.first?.status, .paused)
        XCTAssertTrue(s.notice.contains("账号"))
    }
}

extension WindowIntegrationTests {
    @MainActor
    func testShutdownRetiresPendingLoginWithoutClearingExistingSite() async throws {
        let first = try await launch(persistent: true)
        let phrase = UUID().uuidString
        try await first.accounts.create(passphrase: phrase, confirmation: phrase)
        let old = await first.accounts.begin(.douyin)
        let earlier = fixtureCookie("old", name: "sessionid", domain: "douyin.com")
        let result = await first.accounts.complete(try XCTUnwrap(old), cookies: [earlier])
        XCTAssertEqual(result, .saved)
        let attempt = await first.accounts.begin(.douyin)
        await withCheckedContinuation { done in first.shutdown { done.resume() } }
        let late = fixtureCookie("late", name: "sessionid", domain: "douyin.com")
        let status = await first.accounts.complete(try XCTUnwrap(attempt), cookies: [late])
        XCTAssertEqual(status, .stale)
        let next = try await connect(persistent: true)
        try await next.accounts.unlock(passphrase: phrase)
        let recovered = await next.accounts.authorization(.douyin)
        XCTAssertTrue(recovered?.cookies == [earlier])
    }
}

extension WindowIntegrationTests {
    @MainActor
    func testDisconnectRetiresImportPreviewAndInFlightLogin() async throws {
        let session = try await launch(persistent: true)
        let phrase = UUID().uuidString
        try await session.accounts.create(passphrase: phrase, confirmation: phrase)
        let fixture = work.appendingPathComponent("selected.txt")
        try Data(".douyin.com\tTRUE\t/\tTRUE\t0\tsessionid\tfixture\n".utf8).write(to: fixture)
        let preview = try await session.accounts.preview(file: fixture)
        let pending = await session.accounts.begin(.x)
        let pid = try XCTUnwrap(Int32(String(contentsOf: work.appendingPathComponent("engine/engine.pid"),
                                             encoding: .utf8)))
        guard pid > 1 else { throw CancellationError() }
        XCTAssertEqual(kill(pid, SIGKILL), 0)
        try await waitFor { session.disconnected }
        let changes = await session.accounts.confirm(preview, sites: [.douyin])
        XCTAssertEqual(changes[.douyin], .stale)
        let late = fixtureCookie("late", name: "auth_token", domain: "x.com")
        let result = await session.accounts.complete(try XCTUnwrap(pending), cookies: [late])
        XCTAssertEqual(result, .stale)
        session.start()
        try await waitFor { session.ready }
        await session.refreshAccounts()
        XCTAssertEqual(session.accountStates[.douyin], .signedOut)
        XCTAssertEqual(session.accountStates[.x], .signedOut)
    }
}
