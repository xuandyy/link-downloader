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
    var source: LoginSource?
    var biliMeta: BilibiliLoginMeta?
    var browserName: String?
    var lastBrowserRead: Double?
    var browserRefreshSuspended: Bool?
}

public struct AccountSummary: Sendable {
    // Bind a list action to the login shown when it was requested.
    var revision: UUID?
    public let status: AccountStatus
    public internal(set) var source: LoginSource?
    public internal(set) var expiry: Date?
    public internal(set) var expiresSoon = false
    public internal(set) var browserName: String?
    public internal(set) var lastRefresh: Date?
    public internal(set) var suspended = false
}

public struct AccountSnapshot: Sendable {
    public let lockState: VaultLockState
    public let sites: [AccountSite: AccountSummary]
}

public actor SiteAccounts {
    public static let browserRefreshInterval: TimeInterval = 20 * 60
    public static let bilibiliSoonThreshold: TimeInterval = 36 * 3600
    static let bilibiliRefreshInterval: TimeInterval = 4 * 3600

    private let vault: any CredentialVault
    private var revocations: AccountRevocations
    private let verify: AccountVerifier
    private let didRevoke: AccountRevoker
    private let now: @Sendable () -> Double
    nonisolated let authTransport: (any AuthTransport)?
    nonisolated let browserProfileRoot: URL?
    private var operations: [AccountSite: AccountOperation] = [:]
    private var versions: [AccountSite: UUID] = [:]
    private var checked: [AccountSite: AccountStatus] = [:]
    private var lastBilibiliRefresh: Double?
    private var refreshingBilibili = false
    private var refreshingBrowser = false
    var pendingImport: CookieImport?

    public init() { self.init(directory: nil, verify: { _, _ in .unsupported }) }
    public init(directory: URL) { self.init(directory: directory, verify: { _, _ in .unsupported }) }

    init(
        directory: URL? = nil,
        verify: @escaping AccountVerifier,
        didRevoke: @escaping AccountRevoker = { _, _ in },
        auth: (any AuthTransport)? = nil,
        now: @escaping @Sendable () -> Double = { Date().timeIntervalSince1970 }
    ) {
        self.init(
            vault: PassphraseVault(directory: directory),
            revocationDirectory: directory,
            browserProfileRoot: directory?.appendingPathComponent("browser", isDirectory: true),
            verify: verify,
            didRevoke: didRevoke,
            auth: auth,
            now: now
        )
    }

    init(
        vault: any CredentialVault,
        revocationDirectory: URL? = nil,
        browserProfileRoot: URL? = nil,
        verify: @escaping AccountVerifier,
        didRevoke: @escaping AccountRevoker = { _, _ in },
        auth: (any AuthTransport)? = nil,
        now: @escaping @Sendable () -> Double = { Date().timeIntervalSince1970 }
    ) {
        self.vault = vault
        self.revocations = AccountRevocations(directory: revocationDirectory)
        self.browserProfileRoot = browserProfileRoot
            ?? revocationDirectory?.appendingPathComponent("browser", isDirectory: true)
        self.verify = verify
        self.didRevoke = didRevoke
        self.authTransport = auth
        self.now = now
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
        lastBilibiliRefresh = nil
        for site in AccountSite.allCases { revoke(site) }
        (vault as? PassphraseVault)?.lock()
    }

    public func reset() async throws {
        guard let local = vault as? PassphraseVault else { throw VaultAccessError.unavailable }
        lock()
        if let auth = authTransport, let profileRoot = browserProfileRoot {
            let cleared = await auth.clearBrowserProfiles(profileRoot: profileRoot)
            if !cleared {
                throw CredentialVaultError.clearFailed
            }
        }
        try local.reset()
        for site in AccountSite.allCases { try revocations.finish(site) }
    }

    private func read(_ site: AccountSite) throws -> StoredLogin? {
        try decode(site, data: vault.read(site: site.rawValue))
    }

    private func decode(_ site: AccountSite, data: Data?) throws -> StoredLogin? {
        guard let data else { return nil }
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
        guard !record.expired, let cookies = record.site.usable(record.cookies, now: now())
        else {
            revoke(record.site)
            return nil
        }
        return cookies
    }

    // Keep decrypted records inside this actor. Every authorization still reads the vault afresh.
    func snapshot() -> AccountSnapshot {
        let state = lockState
        guard state == .unlocked else { return AccountSnapshot(lockState: state, sites: [:]) }
        guard let records = try? vault.readAll() else { return AccountSnapshot(lockState: .unavailable, sites: [:]) }
        var sites = [AccountSite: AccountSummary]()
        for site in AccountSite.allCases {
            sites[site] = summary(site, data: records[site.rawValue])
            if site == .bilibili, let status = sites[site]?.status,
               status == .valid || status == .pending || status == .unavailable {
                sites[site]?.revision = grantVersion(site)
            }
        }
        return AccountSnapshot(lockState: state, sites: sites)
    }

    private func summary(_ site: AccountSite, data: Data?) -> AccountSummary {
        if let failure = revocations.failure(site) { return AccountSummary(status: failure) }
        do {
            guard let login = try decode(site, data: data) else { return AccountSummary(status: .signedOut) }
            guard let cookies = live(login), checked[site] != .expired else { return AccountSummary(status: .expired) }
            let expiry = site.loginExpiry(in: cookies)
            return AccountSummary(status: checked[site] ?? .pending, source: login.source, expiry: expiry,
                                  expiresSoon: site == .bilibili && expiresSoon(expiry),
                                  browserName: login.browserName,
                                  lastRefresh: login.lastBrowserRead.map(Date.init(timeIntervalSince1970:)),
                                  suspended: login.source == .chrome && login.browserRefreshSuspended == true)
        } catch { return AccountSummary(status: .unavailable) }
    }

    public func status(_ site: AccountSite) -> AccountStatus {
        guard protection == .available else { return .unavailable }
        do { return summary(site, data: try vault.read(site: site.rawValue)).status }
        catch { return .unavailable }
    }

    func prepareBrowserLogin(_ operation: AccountOperation) -> Bool {
        let site = operation.site
        guard operations[site] == operation, !Task.isCancelled, lockState == .unlocked,
              revocations.failure(site) == nil else { return false }
        do {
            guard var login = try read(site), login.source == .chrome,
                  login.browserRefreshSuspended != true else { return true }
            login.browserRefreshSuspended = true
            try save(login)
            return true
        } catch { return false }
    }

    private func expiresSoon(_ date: Date?) -> Bool {
        guard let expiry = date else { return false }
        let remaining = expiry.timeIntervalSince1970 - now()
        return remaining > 0 && remaining < Self.bilibiliSoonThreshold
    }

    func bilibiliMeta() -> BilibiliLoginMeta? {
        guard lockState == .unlocked, let login = try? read(.bilibili) else { return nil }
        return login.biliMeta
    }

    func storedCookiesForQRSeed(_ site: AccountSite) -> [SessionCookie] {
        guard lockState == .unlocked, let login = try? read(site) else { return [] }
        let keep: Set<String> = ["buvid3", "buvid4", "b_nut"]
        return login.cookies.filter { keep.contains($0.name) && !$0.value.isEmpty }
    }

    func needsBrowserRefresh(_ site: AccountSite) -> Bool {
        guard lockState == .unlocked, authTransport != nil, browserProfileRoot != nil,
              revocations.failure(site) == nil, checked[site] != .expired,
              let login = try? read(site), live(login) != nil,
              login.source == .chrome,
              login.browserRefreshSuspended != true else { return false }
        let last = login.lastBrowserRead ?? 0
        return now() - last >= Self.browserRefreshInterval
    }

    func needsBilibiliRefresh() -> Bool {
        guard lockState == .unlocked, authTransport != nil,
              revocations.failure(.bilibili) == nil, checked[.bilibili] != .expired,
              let login = try? read(.bilibili), let cookies = live(login) else { return false }
        if expiresSoon(AccountSite.bilibili.loginExpiry(in: cookies)) { return true }
        let hasRefreshCapability = login.biliMeta?.refreshToken != nil
            || login.biliMeta?.tvRefreshToken != nil
            || login.source == .biliWeb
            || login.source == .biliTv
        guard hasRefreshCapability else { return false }
        guard let last = lastBilibiliRefresh else { return true }
        return now() - last >= Self.bilibiliRefreshInterval
    }

    private func grantVersion(_ site: AccountSite) -> UUID {
        if let existing = versions[site] { return existing }
        let version = UUID()
        versions[site] = version
        return version
    }

    func authorization(_ site: AccountSite) -> AccountAuthorization? {
        guard protection == .available, revocations.failure(site) == nil, checked[site] != .expired,
              let login = try? read(site), let cookies = live(login) else { return nil }
        let version = grantVersion(site)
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

    func complete(
        _ operation: AccountOperation,
        cookies: [SessionCookie],
        source: LoginSource? = nil,
        biliMeta: BilibiliLoginMeta? = nil,
        browserName: String? = nil,
        browserReadAt: Double? = nil
    ) async -> AccountChange {
        let site = operation.site
        guard operations[site] == operation else { return .stale }
        defer { cancel(operation) }
        guard let candidate = site.usable(cookies, now: now()),
              SessionGrants.fits(site, candidate) else { return .invalid }
        let result = await verify(site, candidate)
        guard operations[site] == operation, !Task.isCancelled else { return .stale }
        guard let live = site.usable(candidate, now: now()) else { return .invalid }
        let identity: String?
        switch result {
        case .expired: return .invalid
        case .offline: return .unavailable
        case .unsupported: identity = nil
        case .valid(let id): identity = id?.isEmpty == false ? id : nil
        }
        do {
            let old = try read(site)
            var login = StoredLogin(
                site: site,
                accountID: UUID(),
                identity: identity,
                cookies: live,
                expired: false,
                source: source,
                biliMeta: biliMeta,
                browserName: browserName,
                lastBrowserRead: browserReadAt,
                browserRefreshSuspended: nil
            )
            if let old, identity != nil ? identity == old.identity : live == old.cookies {
                login.accountID = old.accountID
                login.identity = identity ?? old.identity
            }
            try save(login)
            revoke(site)
            if site == .bilibili { lastBilibiliRefresh = now() }
            if case .valid = result { checked[site] = .valid } else { checked[site] = .pending }
            return .saved
        } catch { return .unavailable }
    }

    public func refreshBilibili(force: Bool = false) async -> AccountStatus {
        guard lockState == .unlocked, let auth = authTransport else { return status(.bilibili) }
        guard revocations.failure(.bilibili) == nil else { return status(.bilibili) }
        guard !refreshingBilibili else { return status(.bilibili) }
        if !force && operations[.bilibili] != nil {
            return status(.bilibili)
        }
        guard let operation = begin(.bilibili) else { return status(.bilibili) }
        refreshingBilibili = true
        defer {
            refreshingBilibili = false
            cancel(operation)
        }
        guard var login = try? read(.bilibili), let liveCookies = live(login) else {
            return status(.bilibili)
        }
        let result = await auth.refreshBilibili(cookies: liveCookies, meta: login.biliMeta, force: force)
        guard operations[.bilibili] == operation, !Task.isCancelled,
              lockState == .unlocked, revocations.failure(.bilibili) == nil else {
            return status(.bilibili)
        }
        var rotated = false
        var needsSave = false
        var shouldRevoke = false
        if result.refreshed,
           let refreshedCookies = AccountSite.bilibili.usable(result.cookies, now: now()),
           SessionGrants.fits(.bilibili, refreshedCookies) {
            login.cookies = refreshedCookies
            if let meta = result.meta {
                login.biliMeta = meta
            }
            rotated = true
            needsSave = true
            shouldRevoke = true
        }
        switch result.state {
        case .offline:
            if rotated {
                do {
                    try save(login)
                } catch {
                    return blockUnsavedLogin(.bilibili)
                }
                revoke(.bilibili)
            }
            checked[.bilibili] = .unavailable
            return status(.bilibili)
        case .expired:
            login.expired = true
            revoke(.bilibili)
            checked[.bilibili] = .expired
            do { try save(login) } catch { return blockUnsavedLogin(.bilibili) }
            return status(.bilibili)
        case .valid:
            lastBilibiliRefresh = now()
            var identitySwitched = false
            if !rotated, let meta = result.meta, meta != login.biliMeta {
                login.biliMeta = meta
                needsSave = true
            }
            if let identity = result.identity, !identity.isEmpty, login.identity != identity {
                if login.identity != nil {
                    login.accountID = UUID()
                    shouldRevoke = true
                    identitySwitched = true
                }
                login.identity = identity
                needsSave = true
            }
            if needsSave {
                do {
                    try save(login)
                } catch {
                    if rotated || identitySwitched { return blockUnsavedLogin(.bilibili) }
                    checked[.bilibili] = .unavailable
                    return status(.bilibili)
                }
                if shouldRevoke {
                    revoke(.bilibili)
                }
            }
            checked[.bilibili] = .valid
            return status(.bilibili)
        }
    }

    public func refreshBrowserSites(force: Bool = false) async -> Bool {
        guard lockState == .unlocked, let auth = authTransport, let profileRoot = browserProfileRoot else {
            return false
        }
        guard !refreshingBrowser else { return false }
        let browserSites: [AccountSite] = [.douyin, .xiaohongshu, .x]
        // Do not disturb an interactive login in progress on any Chrome site.
        guard browserSites.allSatisfy({ operations[$0] == nil }) else { return false }
        let candidates = browserSites.filter { site in
            guard revocations.failure(site) == nil, checked[site] != .expired,
                  let login = try? read(site), live(login) != nil,
                  login.source == .chrome,
                  login.browserRefreshSuspended != true else { return false }
            return true
        }
        guard !candidates.isEmpty else { return false }
        let currentTime = now()
        if !force {
            let anyStale = candidates.contains { site in
                guard let login = try? read(site), login.browserRefreshSuspended != true else { return false }
                let last = login.lastBrowserRead ?? 0
                return currentTime - last >= Self.browserRefreshInterval
            }
            guard anyStale else { return false }
        }
        refreshingBrowser = true
        defer { refreshingBrowser = false }
        var ops: [AccountSite: AccountOperation] = [:]
        for site in candidates {
            guard let op = begin(site) else { continue }
            ops[site] = op
        }
        let sitesToRead = browserSites.filter { ops[$0] != nil }
        guard !sitesToRead.isEmpty else { return false }
        defer {
            for op in ops.values { cancel(op) }
        }
        // Group Chrome sites by saved browserName so Edge/Brave profiles are read with --browser.
        var grouped: [(browser: String?, sites: [AccountSite])] = []
        for site in sitesToRead {
            let rawBrowser = (try? read(site))?.browserName?.trimmingCharacters(in: .whitespacesAndNewlines)
            let browser = (rawBrowser?.isEmpty == false) ? rawBrowser : nil
            if let idx = grouped.firstIndex(where: { $0.browser == browser }) {
                grouped[idx].sites.append(site)
            } else {
                grouped.append((browser: browser, sites: [site]))
            }
        }
        var refreshedAny = false
        for group in grouped {
            let result = await auth.readBrowserCookies(
                profileRoot: profileRoot,
                sites: group.sites,
                browser: group.browser
            )
            guard !Task.isCancelled, lockState == .unlocked else { return refreshedAny }
            guard result.ok else {
                // Including error == "browser_running": keep existing saved cookies untouched.
                continue
            }
            let readTime = now()
            for site in group.sites {
                guard let op = ops[site], operations[site] == op,
                      revocations.failure(site) == nil,
                      let initialLogin = try? read(site), live(initialLogin) != nil,
                      initialLogin.source == .chrome,
                      initialLogin.browserRefreshSuspended != true else { continue }
                let newCookies = result.sites[site] ?? []
                let loggedIn = result.hasLogin[site] ?? false
                if !newCookies.isEmpty, loggedIn,
                   let usable = site.usable(newCookies, now: readTime),
                   SessionGrants.fits(site, usable) {
                    let verification = await verify(site, usable)
                    guard operations[site] == op, !Task.isCancelled,
                          lockState == .unlocked, revocations.failure(site) == nil,
                          var login = try? read(site), live(login) != nil,
                          login.source == .chrome,
                          login.browserRefreshSuspended != true else { continue }
                    switch verification {
                    case .expired:
                        login.lastBrowserRead = readTime
                        _ = try? save(login)
                    case .offline:
                        // Cannot confirm identity while offline; keep saved cookies intact.
                        continue
                    case .unsupported, .valid:
                        // Only a stable identity or an unchanged primary session can bind old jobs.
                        let identity: String?
                        if case .valid(let id) = verification, let id, !id.isEmpty {
                            identity = id
                        } else {
                            identity = nil
                        }
                        let oldSession = login.cookies.first { $0.name == site.requiredCookie && !$0.value.isEmpty }
                        let newSession = usable.first { $0.name == site.requiredCookie && !$0.value.isEmpty }
                        let sameSession = oldSession != nil && oldSession?.value == newSession?.value
                        let sameAccount = identity != nil && login.identity != nil
                            ? identity == login.identity : sameSession
                        if !sameAccount { login.accountID = UUID() }
                        login.identity = identity ?? (sameAccount ? login.identity : nil)
                        let cookiesChanged = usable != login.cookies
                        login.cookies = usable
                        login.lastBrowserRead = readTime
                        if let browser = result.browser, !browser.isEmpty { login.browserName = browser }
                        do {
                            try save(login)
                            if cookiesChanged || !sameAccount { revoke(site) }
                            if case .valid = verification { checked[site] = .valid }
                            else { checked[site] = .pending }
                            refreshedAny = true
                        } catch {
                            if !sameAccount { _ = blockUnsavedLogin(site) }
                        }
                    }
                } else {
                    // Upstream safety rule: empty cookies or missing login cookie must not overwrite valid saved login.
                    // Record lastBrowserRead so we do not spin every request for the next 20 minutes.
                    var login = initialLogin
                    login.lastBrowserRead = readTime
                    _ = try? save(login)
                }
            }
        }
        return refreshedAny
    }

    public func recheck(_ site: AccountSite) async -> AccountStatus {
        if site == .bilibili, authTransport != nil {
            return await refreshBilibili(force: false)
        }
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

    public func logout(_ site: AccountSite) async -> AccountStatus {
        let existing = try? read(site)
        pendingImport?.cookies[site] = nil
        operations[site] = nil
        checked[site] = nil
        if site == .bilibili { lastBilibiliRefresh = nil }
        revoke(site)
        if let local = vault as? PassphraseVault, !local.hasSession { return .unavailable }
        revocations.mark(site)
        guard protection == .available else { return .clearUnrecorded }
        revocations.persist(site)
        do {
            try vault.clear(site: site.rawValue)
        } catch {
            return revocations.failure(site) ?? .clearUnrecorded
        }
        if let auth = authTransport {
            if site == .bilibili, let cookies = existing?.cookies, !cookies.isEmpty {
                await auth.logoutBilibili(cookies: cookies)
            } else if site != .bilibili, let profileRoot = browserProfileRoot {
                // A prior browser login can survive importing a file or switching browsers.
                let cleared = await auth.logoutBrowserSite(
                    profileRoot: profileRoot,
                    site: site,
                    browser: nil
                )
                if !cleared {
                    return revocations.failure(site) ?? .clearFailed
                }
            }
        }
        do {
            try revocations.finish(site)
        } catch {
            return revocations.failure(site) ?? .clearUnrecorded
        }
        return .signedOut
    }
}
