import Foundation

struct VaultFile: Sendable {
    let directory: URL?
    private let name = "sessions.vault"
    private let limit = 8 * 1024 * 1024

    // Open the parent first so creation cannot follow a symlink. Never chmod an existing folder.
    func openDirectory(create: Bool) throws -> Int32? {
        guard let directory, directory.isFileURL, !directory.path.contains("\0"),
              !["", ".", "..", "/"].contains(directory.lastPathComponent) else { throw VaultAccessError.unavailable }
        let flags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW_ANY | O_CLOEXEC
        let path = directory.deletingLastPathComponent().path
        // Foundation canonicalizes the system temporary directory back to /var.
        let canonical = path.hasPrefix("/var/") || path.hasPrefix("/tmp/") ? "/private" + path : path
        let parent = open(canonical, flags)
        guard parent >= 0 else { throw VaultAccessError.unavailable }
        defer { close(parent) }
        let folder = directory.lastPathComponent
        if create, mkdirat(parent, folder, 0o700) != 0, errno != EEXIST { throw VaultAccessError.writeFailed }
        let fd = openat(parent, folder, flags)
        if fd < 0, !create, errno == ENOENT { return nil }
        guard fd >= 0 else { throw VaultAccessError.unavailable }
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_uid == getuid(), info.st_mode & 0o077 == 0 else {
            close(fd)
            throw VaultAccessError.unavailable
        }
        return fd
    }

    func load() throws -> Data? {
        guard let fd = try openDirectory(create: false) else { return nil }
        defer { close(fd) }
        return try read(in: fd)
    }

    private func read(in fd: Int32) throws -> Data? {
        let file = openat(fd, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        if file < 0, errno == ENOENT { return nil }
        guard file >= 0 else { throw VaultAccessError.unavailable }
        defer { close(file) }
        var info = stat()
        guard fstat(file, &info) == 0, info.st_mode & S_IFMT == S_IFREG, info.st_uid == getuid(),
              info.st_mode & 0o077 == 0, info.st_nlink == 1, info.st_size >= 0, info.st_size <= limit
        else { throw VaultAccessError.unavailable }
        var bytes = Data(count: Int(info.st_size) + 1)
        let count = bytes.withUnsafeMutableBytes { Darwin.read(file, $0.baseAddress, $0.count) }
        guard count == info.st_size else { throw VaultAccessError.unavailable }
        bytes.removeLast()
        return bytes
    }

    // Serialize cooperating instances and refuse stale snapshots. Only ciphertext reaches staging.
    func replace(_ bytes: Data, expected: Data?) throws {
        guard bytes.count <= limit, let fd = try openDirectory(create: expected == nil) else {
            throw VaultAccessError.writeFailed
        }
        defer { close(fd) }
        guard flock(fd, LOCK_EX | LOCK_NB) == 0 else { throw VaultAccessError.writeFailed }
        let temp = ".pending-" + UUID().uuidString
        let file = openat(fd, temp, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC | O_NOFOLLOW, 0o600)
        guard file >= 0 else { throw VaultAccessError.writeFailed }
        defer { close(file) }
        var published = false
        defer { if !published { unlinkat(fd, temp, 0) } }
        let count = bytes.withUnsafeBytes { Darwin.write(file, $0.baseAddress, $0.count) }
        guard count == bytes.count, fsync(file) == 0 else { throw VaultAccessError.writeFailed }
        guard try read(in: fd) == expected else {
            throw expected == nil ? VaultAccessError.alreadyExists : .writeFailed
        }
        let flags = expected == nil ? UInt32(RENAME_EXCL) : 0
        guard renameatx_np(fd, temp, fd, name, flags) == 0 else { throw VaultAccessError.writeFailed }
        published = true
    }

    func remove() throws {
        guard let fd = try openDirectory(create: false) else { return }
        defer { close(fd) }
        guard flock(fd, LOCK_EX | LOCK_NB) == 0 else { throw VaultAccessError.writeFailed }
        if try read(in: fd) != nil, unlinkat(fd, name, 0) != 0 { throw VaultAccessError.writeFailed }
    }
}
