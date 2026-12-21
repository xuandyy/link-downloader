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
    private static func get(_ url: URL, cookies: [SessionCookie]) async throws -> Data {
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
        return data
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

    // The initial check stays read-only. Rechecks can renew credentials in mac_auth.
    static func bilibiliVerification(_ data: Data) -> AccountVerification {
        func integer(_ value: Any?) -> Int64? {
            guard let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID() else { return nil }
            return Int64(number.stringValue)
        }
        guard let reply = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let code = integer(reply["code"]) else { return .offline }
        if code == -101 { return .expired }
        guard code == 0, let info = reply["data"] as? [String: Any],
              let login = info["isLogin"] as? NSNumber, CFGetTypeID(login) == CFBooleanGetTypeID() else { return .offline }
        if !login.boolValue { return .expired }
        guard let mid = integer(info["mid"]), mid > 0 else { return .offline }
        return .valid(identity: String(mid))
    }

    static func verify(_ site: AccountSite, _ cookies: [SessionCookie]) async -> AccountVerification {
        do {
            switch site {
            case .bilibili:
                let data = try await get(URL(string: "https://api.bilibili.com/x/web-interface/nav")!, cookies: cookies)
                return bilibiliVerification(data)
            case .xiaohongshu:
                let data = try await get(URL(string: "https://www.xiaohongshu.com/explore")!, cookies: cookies)
                let html = String(decoding: data, as: UTF8.self)
                if html.contains(#""loggedIn":true"#) { return .valid(identity: nil) }
                if html.contains(#""loggedIn":false"#) { return .expired }
                return .unsupported
            case .douyin, .x: return .unsupported
            }
        } catch { return .offline }
    }
}
