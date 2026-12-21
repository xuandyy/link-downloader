import Foundation

/// Authentication is restricted to fixed HTTPS endpoints. Do not let URLSession
/// replay a Cookie header across redirects, share browser state, or cache replies.
private final class LoginPolicy: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

enum LoginService {
    private static let passport = "https://passport.bilibili.com/x/passport-login/web/qrcode/"
    private static func get(_ url: URL, cookies: [SessionCookie] = []) async throws -> (Data, HTTPURLResponse) {
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        config.httpShouldSetCookies = false
        config.timeoutIntervalForResource = 12
        let session = URLSession(configuration: config, delegate: LoginPolicy(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        var request = URLRequest(url: url)
        if !cookies.isEmpty {
            let matching = cookies.filter { cookie in
                guard let host = url.host, host == cookie.domain || (!cookie.hostOnly && host.hasSuffix("." + cookie.domain))
                else { return false }
                let prefix = cookie.path.hasSuffix("/") ? cookie.path : cookie.path + "/"
                return (cookie.expires ?? .infinity) > Date().timeIntervalSince1970 &&
                    (url.path == cookie.path || url.path.hasPrefix(prefix))
            }.sorted { $0.path.count > $1.path.count }
            guard !matching.isEmpty else { throw URLError(.userAuthenticationRequired) }
            request.setValue(matching.map { $0.name + "=" + $0.value }.joined(separator: "; "), forHTTPHeaderField: "Cookie")
        }
        let (bytes, raw) = try await session.bytes(for: request)
        guard let response = raw as? HTTPURLResponse, response.statusCode == 200, response.url == url
        else { throw URLError(.badServerResponse) }
        var data = Data()
        for try await byte in bytes {
            guard data.count < 2_000_000 else { throw URLError(.dataLengthExceedsMaximum) }
            data.append(byte)
        }
        return (data, response)
    }

    private static func payload(_ data: Data) throws -> [String: Any] {
        guard let json = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              json["code"] as? Int == 0, let body = json["data"] as? [String: Any] else {
            throw URLError(.cannotParseResponse)
        }
        return body
    }

    static func generate() async throws -> LoginChallenge {
        let (data, _) = try await get(URL(string: passport + "generate?source=main-fe-header")!)
        return try challenge(from: data)
    }

    static func challenge(from data: Data) throws -> LoginChallenge {
        let body = try payload(data)
        guard let key = body["qrcode_key"] as? String,
              let text = body["url"] as? String else {
            throw URLError(.badServerResponse)
        }
        return try validateChallenge(key: key, payload: text, mode: .web)
    }

    static func validateChallenge(key: String, payload text: String, mode: BilibiliLoginMode) throws -> LoginChallenge {
        guard key.range(of: "^[a-zA-Z0-9_-]{8,128}$", options: .regularExpression) != nil,
              text.utf8.count <= 2048, let url = URLComponents(string: text),
              url.scheme == "https", url.port == nil, url.fragment == nil,
              url.user == nil, url.password == nil else {
            throw URLError(.badServerResponse)
        }
        switch mode {
        case .web:
            // The phone opens this page. Generation and polling stay on passport.
            let scanPage = "https://account.bilibili.com/h5/account-h5/auth/scan-web?"
            guard url.host?.lowercased() == "passport.bilibili.com" || text.hasPrefix(scanPage),
                  url.queryItems?.filter({ $0.name == "qrcode_key" }) == [URLQueryItem(name: "qrcode_key", value: key)]
            else { throw URLError(.badServerResponse) }
        case .tv:
            let host = url.host?.lowercased()
            let trustedHost = host == "passport.bilibili.com"
                || host == "passport.snm0516.aisee.tv"
                || (host == "account.bilibili.com" && url.path.hasPrefix("/h5/account-h5/auth/"))
            guard trustedHost,
                  url.queryItems?.filter({ $0.name == "auth_code" }) == [URLQueryItem(name: "auth_code", value: key)],
                  url.queryItems?.contains(where: { $0.name == "qrcode_key" }) != true
            else { throw URLError(.badServerResponse) }
        }
        return LoginChallenge(key: key, payload: text)
    }

    static func poll(_ key: String) async throws -> LoginPoll {
        let url = URL(string: passport + "poll?source=main-fe-header&qrcode_key=" + key)!
        let (data, response) = try await get(url)
        switch try payload(data)["code"] as? Int {
        case 86101: return .waiting
        case 86090: return .scanned
        case 86038: return .expired
        case 0:
            guard let fields = response.allHeaderFields as? [String: String] else { throw URLError(.badServerResponse) }
            let items = HTTPCookie.cookies(withResponseHeaderFields: fields, for: url)
            let cookies = items.compactMap { cookie -> SessionCookie? in
                let name = cookie.domain.lowercased()
                let domain = name.hasPrefix(".") ? String(name.dropFirst()) : name
                guard AccountSite.cookieOwner(domain) == .bilibili else { return nil }
                return SessionCookie(name: cookie.name, value: cookie.value, domain: domain, path: cookie.path,
                                     secure: cookie.isSecure, hostOnly: !name.hasPrefix("."),
                                     expires: cookie.expiresDate?.timeIntervalSince1970)
            }
            return .confirmed(cookies)
        default: throw URLError(.userAuthenticationRequired)
        }
    }

    static func verify(_ site: AccountSite, _ cookies: [SessionCookie]) async -> AccountVerification {
        do {
            switch site {
            case .bilibili:
                let (data, _) = try await get(URL(string: "https://api.bilibili.com/x/web-interface/nav")!, cookies: cookies)
                guard let json = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                      let info = json["data"] as? [String: Any] else { return .offline }
                if json["code"] as? Int == -101 && info["isLogin"] as? Bool == false { return .expired }
                guard json["code"] as? Int == 0, info["isLogin"] as? Bool == true,
                      let mid = info["mid"] as? Int64, mid > 0 else { return .offline }
                return .valid(identity: String(mid))
            case .xiaohongshu:
                let (data, _) = try await get(URL(string: "https://www.xiaohongshu.com/explore")!, cookies: cookies)
                let html = String(decoding: data, as: UTF8.self)
                if html.contains(#""loggedIn":true"#) { return .valid(identity: nil) }
                if html.contains(#""loggedIn":false"#) { return .expired }
                return .unsupported
            case .douyin, .x: return .unsupported
            }
        } catch { return .offline }
    }
}
