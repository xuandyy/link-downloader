import Foundation

public enum CookieImportError: Error, Equatable {
    case unavailable, unreadable, malformed, noUsableAccounts
}

public struct CookiePreview: Identifiable, Equatable, Sendable {
    public let id = UUID()
    public let sites: [AccountSite]
    public let expires: [AccountSite: Date]
}

// Only the actor holds the selected snapshot. The preview has no file URL or cookie values.
struct CookieImport {
    let preview: CookiePreview
    var cookies: [AccountSite: [SessionCookie]]
    var operations: [AccountSite: AccountOperation] = [:]

    init(file: URL) throws {
        let text = try Self.contents(of: file)
        var groups: [AccountSite: [SessionCookie]] = [:]
        for line in text.split(whereSeparator: \.isNewline) {
            let row = line.hasPrefix("#HttpOnly_") ? line.dropFirst(10) : line
            if row.hasPrefix("#") || row.allSatisfy(\.isWhitespace) { continue }
            let cookie = try Self.parse(row)
            if let site = AccountSite.cookieOwner(cookie.domain) {
                groups[site, default: []].append(cookie)
            }
        }
        let now = Date().timeIntervalSince1970
        var expiry: [AccountSite: Date] = [:]
        for (site, group) in groups {
            guard let live = site.usable(group, now: now), SessionGrants.fits(site, live) else {
                groups[site] = nil
                continue
            }
            groups[site] = live
            let deadline = live.filter { $0.name == site.requiredCookie }.compactMap(\.expires).min()
            expiry[site] = deadline.map(Date.init(timeIntervalSince1970:))
        }
        guard !groups.isEmpty else { throw CookieImportError.noUsableAccounts }
        cookies = groups
        preview = CookiePreview(sites: AccountSite.allCases.filter { groups[$0] != nil }, expires: expiry)
    }

    private static func contents(of file: URL) throws -> String {
        guard file.isFileURL, !file.path.contains("\0") else { throw CookieImportError.unreadable }
        let fd = open(file.path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK)
        guard fd >= 0 else { throw CookieImportError.unreadable }
        defer { close(fd) }
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG, (0...1_048_576).contains(info.st_size)
        else { throw CookieImportError.unreadable }
        var data = Data(count: Int(info.st_size) + 1)
        let count = data.withUnsafeMutableBytes { read(fd, $0.baseAddress, $0.count) }
        guard count == info.st_size else { throw CookieImportError.unreadable }
        data.removeLast()
        if data.starts(with: [0xef, 0xbb, 0xbf]) { data.removeFirst(3) }
        guard let text = String(data: data, encoding: .utf8), !text.contains("\0") else {
            throw CookieImportError.malformed
        }
        return text
    }

    private static func parse(_ row: Substring) throws -> SessionCookie {
        let fields = row.split(separator: "\t", omittingEmptySubsequences: false)
        guard fields.count == 7, ["TRUE", "FALSE"].contains(fields[1]),
              ["TRUE", "FALSE"].contains(fields[3]) else { throw CookieImportError.malformed }
        let domain = fields[0].hasPrefix(".") ? fields[0].dropFirst() : fields[0]
        let stamp = fields[4].isEmpty ? "0" : fields[4]
        guard let seconds = Double(stamp), seconds.isFinite, (0...253402300799).contains(seconds) else {
            throw CookieImportError.malformed
        }
        let cookie = SessionCookie(name: String(fields[5]), value: String(fields[6]),
                                   domain: domain.lowercased(), path: String(fields[2]),
                                   secure: fields[3] == "TRUE", hostOnly: fields[1] == "FALSE",
                                   expires: seconds == 0 ? nil : seconds)
        guard cookie.valid else { throw CookieImportError.malformed }
        return cookie
    }
}

extension SiteAccounts {
    public func preview(file: URL) throws -> CookiePreview {
        if let current = pendingImport { cancel(current.preview) }
        guard protection == .available else { throw CookieImportError.unavailable }
        let selected = try CookieImport(file: file)
        pendingImport = selected
        return selected.preview
    }

    public func cancel(_ preview: CookiePreview) {
        guard let current = pendingImport, current.preview == preview else { return }
        for operation in current.operations.values { cancel(operation) }
        pendingImport = nil
    }

    public func confirm(_ preview: CookiePreview, sites: Set<AccountSite>) async -> [AccountSite: AccountChange] {
        var results = Dictionary(uniqueKeysWithValues: sites.map { ($0, AccountChange.stale) })
        guard let current = pendingImport, current.preview == preview, current.operations.isEmpty else { return results }
        defer { cancel(preview) }
        pendingImport?.cookies.removeAll()
        for site in sites where current.cookies[site] != nil {
            guard let operation = begin(site) else {
                results[site] = .unavailable
                continue
            }
            pendingImport?.operations[site] = operation
        }
        for site in preview.sites where sites.contains(site) {
            guard !Task.isCancelled, pendingImport?.preview == preview,
                  let operation = pendingImport?.operations[site], let cookies = current.cookies[site] else { continue }
            results[site] = await complete(operation, cookies: cookies)
        }
        return results
    }
}
