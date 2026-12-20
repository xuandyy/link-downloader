import os
import Security
import XCTest
@testable import LiveSession

final class CredentialVaultTests: XCTestCase {
    func testUnverifiedBuildRejectsEveryOperation() {
        let vault: any CredentialVault = SystemCredentialVault()
        XCTAssertEqual(vault.protection, .unavailable)
        XCTAssertThrowsError(try vault.read(site: "fixture.invalid")) {
            XCTAssertEqual($0 as? CredentialVaultError, .unverifiedIdentity)
        }
        XCTAssertThrowsError(try vault.save(Data([1]), site: "fixture.invalid")) {
            XCTAssertEqual($0 as? CredentialVaultError, .unverifiedIdentity)
        }
        XCTAssertThrowsError(try vault.clear(site: "fixture.invalid")) {
            XCTAssertEqual($0 as? CredentialVaultError, .unverifiedIdentity)
        }
    }
}


private struct FixtureItems: CredentialItems {
    let values = OSAllocatedUnfairLock(initialState: [String: Data]())
    var readError: OSStatus?
    var writeError: OSStatus?

    func read(site: String) -> (OSStatus, Data?) {
        if let readError { return (readError, nil) }
        return values.withLock {
            guard let data = $0[site] else { return (errSecItemNotFound, nil) }
            return (errSecSuccess, data)
        }
    }

    func add(_ data: Data, site: String) -> OSStatus {
        if let writeError { return writeError }
        return values.withLock {
            guard $0[site] == nil else { return errSecDuplicateItem }
            $0[site] = data
            return errSecSuccess
        }
    }

    func update(_ data: Data, site: String) -> OSStatus {
        if let writeError { return writeError }
        return values.withLock {
            guard $0[site] != nil else { return errSecItemNotFound }
            $0[site] = data
            return errSecSuccess
        }
    }

    func delete(site: String) -> OSStatus {
        if let writeError { return writeError }
        return values.withLock { $0.removeValue(forKey: site) == nil ? errSecItemNotFound : errSecSuccess }
    }
}

extension CredentialVaultTests {
    func testReopenUpdateAndIdempotentClearAreScopedToSite() throws {
        let items = FixtureItems()
        let first = SystemCredentialVault(items: items)
        XCTAssertEqual(first.protection, .available)
        XCTAssertNil(try first.read(site: "a"))
        try first.save(Data([1]), site: "a")
        try first.save(Data([2]), site: "b")
        let second = SystemCredentialVault(items: items)
        XCTAssertEqual(try second.read(site: "a"), Data([1]))
        try second.save(Data([3]), site: "a")
        XCTAssertEqual(try second.read(site: "a"), Data([3]))
        try second.clear(site: "a")
        try second.clear(site: "a")
        XCTAssertNil(try first.read(site: "a"))
        XCTAssertEqual(try first.read(site: "b"), Data([2]))
    }

    func testReadFailuresBlockReplacementAndDeletionUntilAccessReturns() throws {
        var items = FixtureItems()
        let original = SystemCredentialVault(items: items)
        try original.save(Data([1]), site: "a")
        let failures: [(OSStatus, CredentialVaultError)] = [
            (errSecUserCanceled, .denied), (errSecAuthFailed, .denied),
            (errSecDatabaseLocked, .locked), (errSecInteractionNotAllowed, .interactionRequired),
            (errSecInteractionRequired, .interactionRequired), (errSecMissingEntitlement, .unverifiedIdentity),
            (errSecDecode, .readFailed), (errSecSuccess, .readFailed)
        ]
        for (status, error) in failures {
            items.readError = status
            let blocked = SystemCredentialVault(items: items)
            XCTAssertThrowsError(try blocked.read(site: "a")) { XCTAssertEqual($0 as? CredentialVaultError, error) }
            XCTAssertThrowsError(try blocked.save(Data([2]), site: "a")) {
                XCTAssertEqual($0 as? CredentialVaultError, error)
            }
            XCTAssertThrowsError(try blocked.clear(site: "a")) { XCTAssertEqual($0 as? CredentialVaultError, error) }
            XCTAssertEqual(try original.read(site: "a"), Data([1]))
        }
    }

    func testFailedMutationsPreservePreviousValue() throws {
        var items = FixtureItems()
        let original = SystemCredentialVault(items: items)
        try original.save(Data([1]), site: "a")
        for status in [errSecAuthFailed, errSecIO] {
            items.writeError = status
            let blocked = SystemCredentialVault(items: items)
            for site in ["a", "b"] {
                XCTAssertThrowsError(try blocked.save(Data([2]), site: site)) {
                    XCTAssertEqual($0 as? CredentialVaultError, status == errSecIO ? .writeFailed : .denied)
                }
            }
            XCTAssertThrowsError(try blocked.clear(site: "a")) {
                XCTAssertEqual($0 as? CredentialVaultError, status == errSecIO ? .clearFailed : .denied)
            }
            XCTAssertEqual(try original.read(site: "a"), Data([1]))
            XCTAssertNil(try original.read(site: "b"))
        }
    }
}
