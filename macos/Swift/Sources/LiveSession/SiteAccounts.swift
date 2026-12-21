import Foundation

public enum AccountStatus: Sendable {
    case signedOut, pending, valid, expired, unavailable, clearFailed, clearUnrecorded
}

public enum AccountChange: Sendable {
    case saved, invalid, unavailable, stale
}

enum AccountVerification: Sendable {
    case valid(identity: String?), expired, offline, unsupported
}

typealias AccountVerifier = @Sendable (AccountSite, [SessionCookie]) async -> AccountVerification
typealias AccountRevoker = @Sendable (AccountSite, UUID) -> Void

struct AccountOperation: Sendable, Equatable {
    let site: AccountSite
    fileprivate let id = UUID()
}

struct AccountAuthorization: Sendable {
    let accountID, version: UUID
    let cookies: [SessionCookie]
}

private struct StoredLogin: Codable {
    let site: AccountSite
    var accountID: UUID
    var identity: String?
    var cookies: [SessionCookie]
    var expired = false
}

public actor SiteAccounts {
    private let vault: any CredentialVault
    private var revocations: AccountRevocations
    private let verify: AccountVerifier
    private let didRevoke: AccountRevoker
    private var operations: [AccountSite: AccountOperation] = [:]
    private var versions: [AccountSite: UUID] = [:]
    private var checked: [AccountSite: AccountStatus] = [:]
    var pendingImport: CookieImport?

    public init() { self.init(directory: nil, verify: { _, _ in .unsupported }) }
    public init(directory: URL) { self.init(directory: directory, verify: { _, _ in .unsupported }) }

    init(directory: URL? = nil, verify: @escaping AccountVerifier,
         didRevoke: @escaping AccountRevoker = { _, _ in }) {
        self.init(vault: PassphraseVault(directory: directory), revocationDirectory: directory,
                  verify: verify, didRevoke: didRevoke)
    }

    init(vault: any CredentialVault, revocationDirectory: URL? = nil, verify: @escaping AccountVerifier,
         didRevoke: @escaping AccountRevoker = { _, _ in }) {
        self.vault = vault
        revocations = AccountRevocations(directory: revocationDirectory)
        self.verify = verify
        self.didRevoke = didRevoke
    }

    public var protection: CredentialProtection { vault.protection }

    public var lockState: VaultLockState {
        (vault as? PassphraseVault)?.lockState ?? (protection == .available ? .unlocked : .unavailable)
    }

    public func create(passphrase: String, confirmation: String) throws {
        guard let local = vault as? PassphraseVault else { throw VaultAccessError.unavailable }
        try local.create(passphrase: passphrase, confirmation: confirmation)
    }

    public func unlock(passphrase: String) throws {
        guard let local = vault as? PassphraseVault else { throw VaultAccessError.unavailable }
        try local.unlock(passphrase: passphrase)
    }

    func cancelPendingLogins() {
        pendingImport = nil
        operations.removeAll()
    }

    public func lock() {
        cancelPendingLogins()
        checked.removeAll()
        for site in AccountSite.allCases { revoke(site) }
        (vault as? PassphraseVault)?.lock()
    }

    public func reset() throws {
        guard let local = vault as? PassphraseVault else { throw VaultAccessError.unavailable }
        lock()
        try local.reset()
        for site in AccountSite.allCases { try revocations.finish(site) }
    }

    private func read(_ site: AccountSite) throws -> StoredLogin? {
        guard let data = try vault.read(site: site.rawValue) else { return nil }
        let record = try JSONDecoder().decode(StoredLogin.self, from: data)
        guard record.site == site else { throw CredentialVaultError.readFailed }
        return record
    }

    private func save(_ login: StoredLogin) throws {
        try vault.save(JSONEncoder().encode(login), site: login.site.rawValue)
    }

    private func revoke(_ site: AccountSite) {
        if let version = versions.removeValue(forKey: site) { didRevoke(site, version) }
    }

    private func live(_ record: StoredLogin) -> [SessionCookie]? {
        guard !record.expired, let cookies = record.site.usable(record.cookies, now: Date().timeIntervalSince1970)
        else {
            revoke(record.site)
            return nil
        }
        return cookies
    }

    public func status(_ site: AccountSite) -> AccountStatus {
        guard protection == .available else { return .unavailable }
        if let failure = revocations.failure(site) { return failure }
        do {
            guard let login = try read(site) else { return .signedOut }
            guard live(login) != nil else { return .expired }
            return checked[site] ?? .pending
        } catch { return .unavailable }
    }

    /// The website can revoke access earlier. No local estimate for undated logins.
    public func loginExpiry(_ site: AccountSite) -> Date? {
        guard lockState == .unlocked, revocations.failure(site) == nil, checked[site] != .expired,
              let login = try? read(site), let cookies = live(login) else { return nil }
        return site.loginExpiry(in: cookies)
    }

    func authorization(_ site: AccountSite) -> AccountAuthorization? {
        guard protection == .available, revocations.failure(site) == nil, checked[site] != .expired,
              let login = try? read(site), let cookies = live(login) else { return nil }
        let version = versions[site] ?? UUID()
        versions[site] = version
        // Bilibili also sets profile and CSRF cookies. Its player echoes
        // profile fields in media URLs and CC metadata. Only the session
        // cookie is needed for read-only playback. Keep its original scope.
        let playback = site == .bilibili ? cookies.filter { $0.name == site.requiredCookie } : cookies
        return AccountAuthorization(accountID: login.accountID, version: version, cookies: playback)
    }

    func begin(_ site: AccountSite) -> AccountOperation? {
        guard protection == .available, revocations.failure(site) == nil else { return nil }
        pendingImport?.cookies[site] = nil
        let operation = AccountOperation(site: site)
        operations[site] = operation
        return operation
    }

    func cancel(_ operation: AccountOperation) {
        if operations[operation.site] == operation { operations[operation.site] = nil }
    }

    func complete(_ operation: AccountOperation, cookies: [SessionCookie]) async -> AccountChange {
        let site = operation.site
        guard operations[site] == operation else { return .stale }
        defer { cancel(operation) }
        guard let candidate = site.usable(cookies, now: Date().timeIntervalSince1970),
              SessionGrants.fits(site, candidate) else { return .invalid }
        let result = await verify(site, candidate)
        guard operations[site] == operation, !Task.isCancelled else { return .stale }
        guard let live = site.usable(candidate, now: Date().timeIntervalSince1970) else { return .invalid }
        let identity: String?
        switch result {
        case .expired: return .invalid
        case .offline: return .unavailable
        case .unsupported: identity = nil
        case .valid(let id): identity = id?.isEmpty == false ? id : nil
        }
        do {
            let old = try read(site)
            var login = StoredLogin(site: site, accountID: UUID(), identity: identity, cookies: live)
            if let old, identity != nil ? identity == old.identity : live == old.cookies {
                login.accountID = old.accountID
                login.identity = identity ?? old.identity
            }
            try save(login)
            revoke(site)
            if case .valid = result { checked[site] = .valid } else { checked[site] = .pending }
            return .saved
        } catch { return .unavailable }
    }

    public func recheck(_ site: AccountSite) async -> AccountStatus {
        guard let operation = begin(site) else { return status(site) }
        defer { cancel(operation) }
        guard var login = try? read(site), let cookies = live(login) else { return status(site) }
        let result = await verify(site, cookies)
        guard operations[site] == operation, !Task.isCancelled, live(login) != nil else { return status(site) }
        switch result {
        case .expired:
            login.expired = true
            revoke(site)
            checked[site] = .expired
            do { try save(login) } catch { return blockUnsavedLogin(site) }
        case .offline: checked[site] = .unavailable
        case .unsupported: checked[site] = .pending
        case .valid(let identity):
            if let identity, !identity.isEmpty, login.identity != identity {
                if login.identity != nil {
                    login.accountID = UUID()
                    revoke(site)
                }
                login.identity = identity
                do { try save(login) } catch { return blockUnsavedLogin(site) }
            }
            checked[site] = .valid
        }
        return status(site)
    }

    // A rejected or switched account must not regain the previous job association on unlock.
    private func blockUnsavedLogin(_ site: AccountSite) -> AccountStatus {
        revoke(site)
        revocations.mark(site)
        guard protection == .available else { return .clearUnrecorded }
        revocations.persist(site)
        return revocations.failure(site) ?? .clearUnrecorded
    }

    public func logout(_ site: AccountSite) -> AccountStatus {
        pendingImport?.cookies[site] = nil
        operations[site] = nil
        checked[site] = nil
        revoke(site)
        if let local = vault as? PassphraseVault, !local.hasSession { return .unavailable }
        revocations.mark(site)
        guard protection == .available else { return .clearUnrecorded }
        revocations.persist(site)
        do {
            try vault.clear(site: site.rawValue)
            try revocations.finish(site)
            return .signedOut
        } catch { return revocations.failure(site) ?? .clearUnrecorded }
    }
}
