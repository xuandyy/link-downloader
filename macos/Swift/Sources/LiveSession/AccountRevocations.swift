import Foundation

// A failed clear must stay blocked even after restarting. The marker is empty and never holds an ID.
struct AccountRevocations {
    let directory: URL?
    private var pending = Set<AccountSite>()

    init(directory: URL?) { self.directory = directory }

    func contains(_ site: AccountSite) -> Bool {
        if pending.contains(site) { return true }
        guard let directory else { return false }
        let fd = open(directory.path, O_DIRECTORY | O_NOFOLLOW | O_RDONLY | O_CLOEXEC)
        guard fd >= 0 else { return true }
        defer { close(fd) }
        var info = stat()
        return fstatat(fd, marker(site), &info, AT_SYMLINK_NOFOLLOW) == 0 || errno != ENOENT
    }

    mutating func mark(_ site: AccountSite) {
        pending.insert(site)
        guard let directory else { return }
        let fd = open(directory.path, O_DIRECTORY | O_NOFOLLOW | O_RDONLY | O_CLOEXEC)
        guard fd >= 0 else { return }
        defer { close(fd) }
        _ = mkdirat(fd, marker(site), 0o700)
    }

    mutating func finish(_ site: AccountSite) throws {
        if let directory {
            let fd = open(directory.path, O_DIRECTORY | O_NOFOLLOW | O_RDONLY | O_CLOEXEC)
            guard fd >= 0 else { throw CredentialVaultError.clearFailed }
            defer { close(fd) }
            guard unlinkat(fd, marker(site), AT_REMOVEDIR) == 0 || errno == ENOENT else {
                throw CredentialVaultError.clearFailed
            }
        }
        pending.remove(site)
    }

    private func marker(_ site: AccountSite) -> String { "clear-" + site.rawValue }
}
