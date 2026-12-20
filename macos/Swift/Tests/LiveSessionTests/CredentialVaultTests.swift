import Foundation
import XCTest
@testable import LiveSession

final class CredentialVaultTests: XCTestCase {
    let root = URL.temporaryDirectory.resolvingSymlinksInPath().appending(component: UUID().uuidString)
    var directory: URL { root.appending(component: "accounts") }
    var file: URL { directory.appending(component: "sessions.vault") }
    let phrase = "  虚构口令，仅限测试，不使用真实资料  "
    let value = Data("synthetic-credential-fixture".utf8)

    override func setUpWithError() throws {
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
    }

    override func tearDownWithError() throws {
        try FileManager.default.removeItem(at: root)
    }

    func testCreateRequiresConfirmationAndDoesNotWritePlaintext() throws {
        let vault = PassphraseVault(directory: directory)
        XCTAssertEqual(vault.lockState, .empty)
        XCTAssertFalse(FileManager.default.fileExists(atPath: directory.path))
        for short in ["", "短口令", String(repeating: " ", count: 15)] {
            XCTAssertThrowsError(try vault.create(passphrase: short, confirmation: short)) {
                XCTAssertEqual($0 as? VaultAccessError, .invalidPassphrase)
            }
        }
        XCTAssertThrowsError(try vault.create(passphrase: phrase, confirmation: phrase + " ")) {
            XCTAssertEqual($0 as? VaultAccessError, .confirmationMismatch)
        }
        try vault.create(passphrase: phrase, confirmation: phrase)
        XCTAssertEqual(vault.lockState, .unlocked)
        XCTAssertNil(try vault.read(site: "a"))
        try vault.save(value, site: "a")
        try vault.save(Data([2]), site: "b")
        let bytes = try Data(contentsOf: file)
        XCTAssertNil(bytes.range(of: value))
        XCTAssertNil(bytes.range(of: Data(value.base64EncodedString().utf8)))
        XCTAssertNil(bytes.range(of: Data(phrase.utf8)))
        let reopened = PassphraseVault(directory: directory)
        XCTAssertEqual(reopened.lockState, .locked)
        XCTAssertThrowsError(try reopened.read(site: "a"))
        XCTAssertThrowsError(try reopened.create(passphrase: phrase, confirmation: phrase))
        XCTAssertThrowsError(try reopened.unlock(passphrase: phrase.trimmingCharacters(in: .whitespaces))) {
            XCTAssertEqual($0 as? VaultAccessError, .wrongPassphraseOrDamaged)
        }
        XCTAssertEqual(try Data(contentsOf: file), bytes)
        try reopened.unlock(passphrase: phrase)
        XCTAssertEqual(try reopened.read(site: "a"), value)
        try reopened.clear(site: "a")
        try reopened.clear(site: "a")
        XCTAssertNil(try reopened.read(site: "a"))
        XCTAssertEqual(try reopened.read(site: "b"), Data([2]))
        reopened.lock()
        XCTAssertThrowsError(try reopened.clear(site: "b"))
    }

    func testTamperAndStaleWriterNeverReplaceFile() throws {
        let first = PassphraseVault(directory: directory)
        try first.create(passphrase: phrase, confirmation: phrase)
        try first.save(value, site: "a")
        let second = PassphraseVault(directory: directory)
        try second.unlock(passphrase: phrase)
        try second.save(Data([3]), site: "a")
        let good = try Data(contentsOf: file)
        XCTAssertThrowsError(try first.save(Data([1]), site: "b"))
        XCTAssertEqual(try Data(contentsOf: file), good)
        var damaged = good
        damaged[damaged.count - 1] ^= 1
        try damaged.write(to: file)
        XCTAssertThrowsError(try second.read(site: "a"))
        XCTAssertThrowsError(try second.save(Data(), site: "a"))
        XCTAssertThrowsError(try second.clear(site: "a"))
        let reopened = PassphraseVault(directory: directory)
        XCTAssertThrowsError(try reopened.unlock(passphrase: phrase))
        XCTAssertEqual(try Data(contentsOf: file), damaged)
        try good.write(to: file)
        try reopened.unlock(passphrase: phrase)
        XCTAssertEqual(try reopened.read(site: "a"), Data([3]))
        try reopened.reset()
        XCTAssertEqual(reopened.lockState, .empty)
        XCTAssertThrowsError(try reopened.unlock(passphrase: phrase))
        XCTAssertFalse(FileManager.default.fileExists(atPath: file.path))
    }
}

extension CredentialVaultTests {
    func testLinkSubstitutionAndWriteContentionPreservePreviousValue() throws {
        let vault = PassphraseVault(directory: directory)
        try vault.create(passphrase: phrase, confirmation: phrase)
        try vault.save(value, site: "a")
        let original = try Data(contentsOf: file)
        let fd = open(directory.path, O_RDONLY | O_DIRECTORY)
        XCTAssertGreaterThanOrEqual(fd, 0)
        defer { close(fd) }
        XCTAssertEqual(flock(fd, LOCK_EX | LOCK_NB), 0)
        XCTAssertThrowsError(try vault.save(Data(), site: "a"))
        XCTAssertThrowsError(try vault.clear(site: "a"))
        XCTAssertEqual(flock(fd, LOCK_UN), 0)
        XCTAssertEqual(try vault.read(site: "a"), value)
        let fm = FileManager.default
        let other = root.appending(component: "other")
        try fm.linkItem(at: file, to: other)
        XCTAssertThrowsError(try vault.save(Data(), site: "a"))
        XCTAssertThrowsError(try vault.reset())
        try fm.removeItem(at: file)
        try fm.createSymbolicLink(at: file, withDestinationURL: other)
        XCTAssertThrowsError(try vault.unlock(passphrase: phrase))
        XCTAssertThrowsError(try vault.reset())
        XCTAssertEqual(try Data(contentsOf: other), original)
        try fm.removeItem(at: file)
        try fm.moveItem(at: other, to: file)
        try fm.moveItem(at: directory, to: other)
        try fm.createSymbolicLink(at: directory, withDestinationURL: other)
        XCTAssertThrowsError(try vault.unlock(passphrase: phrase))
        XCTAssertThrowsError(try vault.reset())
        XCTAssertEqual(try Data(contentsOf: file), original)
    }

    func testLockAndResetRevokeInFlightOperationsAndCurrentAuthorization() async throws {
        let accounts = SiteAccounts(directory: directory)
        let unavailable = await accounts.begin(.bilibili)
        XCTAssertNil(unavailable)
        try await accounts.create(passphrase: phrase, confirmation: phrase)
        let operation = await accounts.begin(.bilibili)
        let saved = await accounts.complete(try XCTUnwrap(operation), cookies: [fixtureCookie("first")])
        XCTAssertEqual(saved, .saved)
        let delayed = await accounts.begin(.bilibili)
        await accounts.lock()
        let afterLock = await accounts.authorization(.bilibili)
        XCTAssertNil(afterLock)
        try await accounts.unlock(passphrase: phrase)
        let stale = await accounts.complete(try XCTUnwrap(delayed), cookies: [fixtureCookie("second")])
        XCTAssertEqual(stale, .stale)
        let restored = await accounts.authorization(.bilibili)
        XCTAssertEqual(restored?.cookies.first?.value, "first")
        try await accounts.reset()
        let erased = await accounts.authorization(.bilibili)
        XCTAssertNil(erased)
        let state = await accounts.lockState
        XCTAssertEqual(state, .empty)
    }
}

extension CredentialVaultTests {
    func testCanonicalUnicodeAndSignificantSpacesUseTheSameConfirmationAndUnlockRules() throws {
        let vault = PassphraseVault(directory: directory)
        let composed = "  虚构测试口令包含重音字符é  "
        let decomposed = composed.decomposedStringWithCanonicalMapping
        try vault.create(passphrase: composed, confirmation: decomposed)
        vault.lock()
        try vault.unlock(passphrase: decomposed)
        XCTAssertEqual(vault.lockState, .unlocked)
        vault.lock()
        XCTAssertThrowsError(try vault.unlock(passphrase: composed.trimmingCharacters(in: .whitespaces)))
    }

    func testFailedLogoutWarnsWhenRevocationCannotSurviveRestart() async throws {
        let accounts = SiteAccounts(directory: directory)
        try await accounts.create(passphrase: phrase, confirmation: phrase)
        let operation = await accounts.begin(.bilibili)
        let saved = await accounts.complete(try XCTUnwrap(operation), cookies: [fixtureCookie("fixture")])
        XCTAssertEqual(saved, .saved)
        XCTAssertEqual(chmod(directory.path, 0o500), 0)
        defer { chmod(directory.path, 0o700) }
        let outcome = await accounts.logout(.bilibili)
        XCTAssertEqual(outcome, .clearUnrecorded)
        let current = await accounts.authorization(.bilibili)
        XCTAssertNil(current)
        let status = await accounts.status(.bilibili)
        XCTAssertEqual(status, .clearUnrecorded)
        XCTAssertEqual(chmod(directory.path, 0o700), 0)
        let restart = SiteAccounts(directory: directory)
        try await restart.unlock(passphrase: phrase)
        let residual = await restart.status(.bilibili)
        XCTAssertEqual(residual, .pending)
        let retried = await accounts.logout(.bilibili)
        XCTAssertEqual(retried, .signedOut)
        let reopened = SiteAccounts(directory: directory)
        try await reopened.unlock(passphrase: phrase)
        let absent = await reopened.status(.bilibili)
        XCTAssertEqual(absent, .signedOut)
    }
}

extension CredentialVaultTests {
    func testDirectorySwapDuringLogoutDoesNotReenableOldCredentialsOnRestoration() async throws {
        let accounts = SiteAccounts(directory: directory)
        try await accounts.create(passphrase: phrase, confirmation: phrase)
        let operation = await accounts.begin(.bilibili)
        let saved = await accounts.complete(try XCTUnwrap(operation), cookies: [fixtureCookie("fixture")])
        XCTAssertEqual(saved, .saved)
        let parked = root.appending(component: "parked")
        try FileManager.default.moveItem(at: directory, to: parked)
        let result = await accounts.logout(.bilibili)
        XCTAssertEqual(result, .clearUnrecorded)
        try FileManager.default.moveItem(at: parked, to: directory)
        let authorization = await accounts.authorization(.bilibili)
        XCTAssertNil(authorization)
        let status = await accounts.status(.bilibili)
        XCTAssertEqual(status, .clearUnrecorded)
        let retried = await accounts.logout(.bilibili)
        XCTAssertEqual(retried, .signedOut)
    }
}

extension CredentialVaultTests {
    func testFailedRecheckWritePermanentlyRevokesBothExpiredAndSwitchedIdentity() async throws {
        for changed in [false, true] {
            let accounts = SiteAccounts(directory: directory, verify: { _, cookies in
                .valid(identity: "original")
            })
            try await accounts.create(passphrase: phrase, confirmation: phrase)
            let operation = await accounts.begin(.bilibili)
            let saved = await accounts.complete(try XCTUnwrap(operation), cookies: [fixtureCookie("fixture")])
            XCTAssertEqual(saved, .saved)
            await accounts.lock()
            let second = SiteAccounts(directory: directory, verify: { _, _ in
                changed ? .valid(identity: "changed") : .expired
            })
            try await second.unlock(passphrase: phrase)
            let before = await second.authorization(.bilibili)
            XCTAssertNotNil(before)
            let fd = open(directory.path, O_RDONLY | O_DIRECTORY)
            defer { close(fd) }
            XCTAssertEqual(flock(fd, LOCK_EX | LOCK_NB), 0)
            let state = await second.recheck(.bilibili)
            XCTAssertEqual(state, .clearFailed)
            XCTAssertEqual(flock(fd, LOCK_UN), 0)
            await second.lock()
            try await second.unlock(passphrase: phrase)
            let after = await second.authorization(.bilibili)
            XCTAssertNil(after)
            let third = SiteAccounts(directory: directory)
            try await third.unlock(passphrase: phrase)
            let restarted = await third.authorization(.bilibili)
            XCTAssertNil(restarted)
            let cleared = await third.logout(.bilibili)
            XCTAssertEqual(cleared, .signedOut)
            try await third.reset()
        }
    }
}
