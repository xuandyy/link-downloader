import Foundation

public enum AccountSite: String, CaseIterable, Codable, Sendable {
    case bilibili, douyin, xiaohongshu, x

    public static func forHost(_ host: String) -> Self? {
        let domain = host.lowercased()
        guard validDomain(domain) else { return nil }
        if let owner = cookieOwner(domain) { return owner }
        // Link attribution only. Never include these aliases in the cookie allowlist.
        if matches(domain, ["b23.tv", "bili2233.cn", "bilibili.tv"]) { return .bilibili }
        if matches(domain, ["xhslink.cn", "xhslink.com", "rednote.com"]) { return .xiaohongshu }
        if matches(domain, ["t.co"]) { return .x }
        return nil
    }

    private static func matches(_ domain: String, _ roots: [String]) -> Bool {
        roots.contains { domain == $0 || domain.hasSuffix("." + $0) }
    }

    static func cookieOwner(_ domain: String) -> Self? {
        guard validDomain(domain) else { return nil }
        if matches(domain, ["bilibili.com"]) { return .bilibili }
        if matches(domain, ["douyin.com"]) { return .douyin }
        if matches(domain, ["xiaohongshu.com"]) { return .xiaohongshu }
        if matches(domain, ["x.com", "twitter.com"]) { return .x }
        return nil
    }

    private static func validDomain(_ domain: String) -> Bool {
        domain.utf8.count <= 253 && domain.split(separator: ".", omittingEmptySubsequences: false).allSatisfy {
            (1...63).contains($0.utf8.count) && !$0.hasPrefix("-") && !$0.hasSuffix("-")
                && $0.utf8.allSatisfy { (97...122).contains($0) || (48...57).contains($0) || $0 == 45 }
        }
    }

    var requiredCookie: String {
        switch self {
        case .bilibili: return "SESSDATA"
        case .douyin: return "sessionid"
        case .xiaohongshu: return "web_session"
        case .x: return "auth_token"
        }
    }

    func loginExpiry(in live: [SessionCookie]) -> Date? {
        let deadline = live.filter { $0.name == requiredCookie && !$0.value.isEmpty }.compactMap(\.expires).min()
        return deadline.map(Date.init(timeIntervalSince1970:))
    }

    func usable(_ cookies: [SessionCookie], now: Double) -> [SessionCookie]? {
        guard cookies.allSatisfy({ $0.valid && Self.cookieOwner($0.domain) == self }) else { return nil }
        let live = cookies.filter { ($0.expires ?? .infinity) > now }
        guard live.count <= 256, Set(live.map { [$0.name, $0.domain, $0.path] }).count == live.count else {
            return nil
        }
        let login = live.filter { $0.name == requiredCookie && !$0.value.isEmpty }
        guard Set(login.map(\.value)).count == 1 else { return nil }
        return live
    }
}

struct SessionCookie: Codable, Equatable, Sendable, CustomStringConvertible {
    let name, value, domain, path: String
    let secure, hostOnly: Bool
    let expires: Double?

    var description: String { "<session cookie>" }

    var valid: Bool {
        let separators = "()<>@,;:\\\"/[]?={}"
        return !name.isEmpty && name.utf8.allSatisfy { (33...126).contains($0) && !separators.utf8.contains($0) }
            && value.utf8.allSatisfy { (33...126).contains($0) && $0 != 59 }
            && path.hasPrefix("/") && path.utf8.allSatisfy { (32...126).contains($0) && $0 != 59 }
            && (expires.map { $0.isFinite && $0 >= 0 } ?? true)
            && (!name.hasPrefix("__Secure-") || secure)
            && (!name.hasPrefix("__Host-") || (secure && hostOnly && path == "/"))
    }
}
