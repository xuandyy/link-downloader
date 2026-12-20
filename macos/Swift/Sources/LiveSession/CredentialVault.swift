import Foundation
import LocalAuthentication
import Security

public enum CredentialProtection: Sendable {
    case unavailable, available
}

enum CredentialVaultError: Error, Equatable {
    case unverifiedIdentity, denied, locked, interactionRequired
    case readFailed, writeFailed, clearFailed
}

// Called serially by the account owner, off the UI thread. Only a missing item returns nil.
protocol CredentialVault: Sendable {
    var protection: CredentialProtection { get }
    func read(site: String) throws -> Data?
    func save(_ data: Data, site: String) throws
    func clear(site: String) throws
}

protocol CredentialItems: Sendable {
    func read(site: String) -> (OSStatus, Data?)
    func add(_ data: Data, site: String) -> OSStatus
    func update(_ data: Data, site: String) -> OSStatus
    func delete(site: String) -> OSStatus
}

struct SystemCredentialVault: CredentialVault {
    private let items: (any CredentialItems)?

    init() { items = DataProtectionItems() }
    init(items: any CredentialItems) { self.items = items }

    var protection: CredentialProtection { items == nil ? .unavailable : .available }

    func read(site: String) throws -> Data? {
        guard let items else { throw CredentialVaultError.unverifiedIdentity }
        let (status, data) = items.read(site: site)
        guard status != errSecItemNotFound else { return nil }
        try check(status, otherwise: .readFailed)
        guard let data else { throw CredentialVaultError.readFailed }
        return data
    }

    func save(_ data: Data, site: String) throws {
        guard let items else { throw CredentialVaultError.unverifiedIdentity }
        // Never delete before replacing, or retry a failed update as an insert.
        let missing = try read(site: site) == nil
        let status = missing ? items.add(data, site: site) : items.update(data, site: site)
        try check(status, otherwise: .writeFailed)
    }

    func clear(site: String) throws {
        guard let items else { throw CredentialVaultError.unverifiedIdentity }
        guard try read(site: site) != nil else { return }
        let status = items.delete(site: site)
        if status != errSecItemNotFound { try check(status, otherwise: .clearFailed) }
    }

    private func check(_ status: OSStatus, otherwise failure: CredentialVaultError) throws {
        switch status {
        case errSecSuccess: return
        case errSecMissingEntitlement: throw CredentialVaultError.unverifiedIdentity
        case errSecUserCanceled, errSecAuthFailed: throw CredentialVaultError.denied
        case errSecDatabaseLocked: throw CredentialVaultError.locked
        // UI is disabled. These statuses alone cannot establish that the keychain is locked.
        case errSecInteractionNotAllowed, errSecInteractionRequired: throw CredentialVaultError.interactionRequired
        default: throw failure
        }
    }
}

private struct DataProtectionItems: CredentialItems {
    // Keep unset until a stable signing identity and its dedicated group pass the replacement test.
    private static let approvedPrefix: String? = nil
    private static let bundleID = "io.github.xuandyy.LinkDownloader"
    private let accessGroup: String

    init?() {
        guard let prefix = Self.approvedPrefix, !prefix.isEmpty,
              Bundle.main.bundleIdentifier == Self.bundleID,
              let task = SecTaskCreateFromSelf(nil) else { return nil }
        let appID = prefix + "." + Self.bundleID
        let group = appID + ".credentials"
        guard SecTaskCopyValueForEntitlement(task, "com.apple.application-identifier" as CFString, nil)
                  as? String == appID,
              let groups = SecTaskCopyValueForEntitlement(task, "keychain-access-groups" as CFString, nil)
                  as? [String], groups.contains(group) else { return nil }
        accessGroup = group
    }

    private func query(site: String) -> [String: Any] {
        let context = LAContext()
        context.interactionNotAllowed = true
        return [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrAccessGroup as String: accessGroup,
            kSecAttrService as String: Self.bundleID + ".session",
            kSecAttrAccount as String: site,
            kSecUseDataProtectionKeychain as String: true,
            kSecAttrSynchronizable as String: false,
            kSecUseAuthenticationContext as String: context
        ]
    }

    func read(site: String) -> (OSStatus, Data?) {
        var request = query(site: site)
        request[kSecReturnData as String] = true
        request[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let status = SecItemCopyMatching(request as CFDictionary, &result)
        return (status, result as? Data)
    }

    func add(_ data: Data, site: String) -> OSStatus {
        var request = query(site: site)
        request[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        request[kSecValueData as String] = data
        return SecItemAdd(request as CFDictionary, nil)
    }

    func update(_ data: Data, site: String) -> OSStatus {
        SecItemUpdate(query(site: site) as CFDictionary, [kSecValueData as String: data] as CFDictionary)
    }

    func delete(site: String) -> OSStatus {
        SecItemDelete(query(site: site) as CFDictionary)
    }
}
