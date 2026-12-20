import Foundation

// A failed clear must stay blocked even after restarting. The marker is empty and never holds an ID.
struct AccountRevocations {
    let directory: URL?
    private var pending = Set<AccountSite>()

    init(directory: URL?) { self.directory = directory }

    func failure(_ site: AccountSite) -> AccountStatus? {
        guard let directory else { return pending.contains(site) ? .clearUnrecorded : nil }
        guard let fd = try? VaultFile(directory: directory).openDirectory(create: false) else {
            return pending.contains(site) ? .clearUnrecorded : .unavailable
        }
        defer { close(fd) }
        var info = stat()
        if fstatat(fd, marker(site), &info, AT_SYMLINK_NOFOLLOW) == 0 {
            return info.st_mode & S_IFMT == S_IFDIR ? .clearFailed : .clearUnrecorded
        }
        if pending.contains(site) { return .clearUnrecorded }
        return errno == ENOENT ? nil : .unavailable
    }

    mutating func mark(_ site: AccountSite, persist: Bool) {
        pending.insert(site)
        guard persist else { return }
        guard let directory,
              let fd = try? VaultFile(directory: directory).openDirectory(create: false) else { return }
        defer { close(fd) }
        // If this and the actual clear both fail, failure(_:) reports the restart risk.
        _ = mkdirat(fd, marker(site), 0o700)
    }

    mutating func finish(_ site: AccountSite) throws {
        if let directory {
            guard let fd = try VaultFile(directory: directory).openDirectory(create: false) else {
                throw CredentialVaultError.clearFailed
            }
            defer { close(fd) }
            guard unlinkat(fd, marker(site), AT_REMOVEDIR) == 0 || errno == ENOENT else {
                throw CredentialVaultError.clearFailed
            }
        }
        pending.remove(site)
    }

    private func marker(_ site: AccountSite) -> String { "clear-" + site.rawValue }
}
