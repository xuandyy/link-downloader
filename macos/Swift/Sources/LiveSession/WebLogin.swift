import Combine
import WebKit

/// One disposable browser per login attempt. Only the account actor can commit a result.
@MainActor
public final class WebLogin: NSObject, ObservableObject, WKNavigationDelegate, WKUIDelegate {
    public enum State: Equatable {
        case initial, loading, ready, verifying, restricted, httpError(Int), loadFailed, unavailable, closed
    }
    @Published public private(set) var state: State = .initial
    public var page: NSView? { view }
    public var host: String? { view?.url?.host }
    private(set) var view: WKWebView?
    private let accounts: SiteAccounts
    private let site: AccountSite
    private var operation: AccountOperation?
    private var verification: Task<AccountChange, Never>?

    public init(accounts: SiteAccounts, site: AccountSite) {
        self.accounts = accounts
        self.site = site
    }

    private var entry: URL? {
        switch site {
        case .douyin: return URL(string: "https://www.douyin.com/")
        case .xiaohongshu: return URL(string: "https://www.xiaohongshu.com/explore")
        default: return nil
        }
    }

    // Navigation callbacks alone do not cover subresources. Block outside
    // documents and never send cookies to external static asset hosts.
    private func rules(for entry: URL) async throws -> WKContentRuleList {
        let folder = URL.temporaryDirectory.appending(component: UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: folder) }
        guard let host = entry.host, host.hasPrefix("www.") else { throw URLError(.badURL) }
        let domain = String(host.dropFirst(4)).replacingOccurrences(of: ".", with: #"\\."#)
        let rules = #"""
        [
          {"trigger":{"url-filter":".*"},"action":{"type":"block-cookies"}},
          {"trigger":{"url-filter":".*","resource-type":["document"]},"action":{"type":"block"}},
          {"trigger":{"url-filter":"^https://([a-z0-9-]+\\.)*\#(domain)(:443)?/"},"action":{"type":"ignore-previous-rules"}}
        ]
        """#
        guard let store = WKContentRuleListStore(url: folder),
              let policy = try await store.compileContentRuleList(
                forIdentifier: site.rawValue, encodedContentRuleList: rules)
        else { throw URLError(.cannotLoadFromNetwork) }
        return policy
    }

    public func start() async {
        await start { view, url in view.load(URLRequest(url: url)) }
    }

    func start(load: (WKWebView, URL) -> Void) async {
        guard state == .initial else { return }
        state = .loading
        guard let entry, let attempt = await accounts.begin(site) else {
            if state == .loading { state = .unavailable }
            return
        }
        guard state == .loading, !Task.isCancelled else {
            await accounts.cancel(attempt)
            return
        }
        operation = attempt
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
        do {
            let policy = try await rules(for: entry)
            guard self.operation == attempt, !Task.isCancelled else {
                await cancel()
                return
            }
            configuration.userContentController.add(policy)
        } catch {
            fail(.unavailable)
            return
        }
        let browser = WKWebView(frame: .zero, configuration: configuration)
        browser.navigationDelegate = self
        browser.uiDelegate = self
        view = browser
        load(browser, entry)
    }

    public func confirm() async -> AccountChange {
        guard state == .ready, let operation, let view, allows(view.url) else { return .stale }
        state = .verifying
        view.stopLoading()
        let cookies = await view.configuration.websiteDataStore.httpCookieStore.allCookies()
        guard state == .verifying, self.operation == operation else { return .stale }
        let candidate = cookies.compactMap { cookie -> SessionCookie? in
            let domain = cookie.domain.lowercased()
            let host = domain.hasPrefix(".") ? String(domain.dropFirst()) : domain
            guard AccountSite.cookieOwner(host) == site else { return nil }
            return SessionCookie(name: cookie.name, value: cookie.value, domain: host, path: cookie.path,
                                 secure: cookie.isSecure, hostOnly: !domain.hasPrefix("."),
                                 expires: cookie.expiresDate?.timeIntervalSince1970)
        }
        // The page can finish loading long before the user signs in. Keep the
        // isolated browser open on an early click. Never submit automatically.
        guard candidate.contains(where: { $0.name == site.requiredCookie && !$0.value.isEmpty }) else {
            state = .ready
            return .invalid
        }
        let check = Task { await accounts.complete(operation, cookies: candidate) }
        verification = check
        let change = await check.value
        verification = nil
        guard state == .verifying else { return .stale }
        await cancel()
        return change
    }

    public func cancel() async {
        verification?.cancel()
        state = .closed
        await clear()
    }

    private func clear() async {
        let attempt = operation
        operation = nil
        let browser = view
        view = nil
        browser?.navigationDelegate = nil
        browser?.uiDelegate = nil
        browser?.stopLoading()
        if let attempt { await accounts.cancel(attempt) }
        await browser?.configuration.websiteDataStore.removeData(
            ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast)
    }

    private func fail(_ reason: State) {
        guard state == .loading || state == .ready else { return }
        state = reason
        Task { await clear() }
    }

    private func allows(_ url: URL?) -> Bool {
        guard let url, url.scheme == "https", url.user == nil, url.password == nil,
              url.port == nil || url.port == 443, let host = url.host?.lowercased() else { return false }
        return AccountSite.cookieOwner(host) == site
    }

    public func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async
        -> WKNavigationActionPolicy {
        guard view === webView, state == .loading || state == .ready else { return .cancel }
        return actionPolicy(action.request.url, mainFrame: action.targetFrame?.isMainFrame,
                            download: action.shouldPerformDownload)
    }

    func actionPolicy(_ url: URL?, mainFrame: Bool?, download: Bool) -> WKNavigationActionPolicy {
        // A denied iframe (including about:blank) or popup must not retire the main page.
        guard let mainFrame else { return .cancel }
        guard allows(url), !download else {
            if mainFrame { fail(.restricted) }
            return .cancel
        }
        if mainFrame { state = .loading }
        return .allow
    }

    public func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse) async
        -> WKNavigationResponsePolicy {
        guard view === webView, state == .loading || state == .ready else { return .cancel }
        return responsePolicy(response.response.url, mainFrame: response.isForMainFrame,
                              displayable: response.canShowMIMEType,
                              status: (response.response as? HTTPURLResponse)?.statusCode)
    }

    func responsePolicy(_ url: URL?, mainFrame: Bool, displayable: Bool, status: Int?) -> WKNavigationResponsePolicy {
        guard allows(url) else {
            if mainFrame { fail(.restricted) }
            return .cancel
        }
        if let status, status >= 400 {
            if mainFrame { fail(.httpError(status)) }
            return .cancel
        }
        guard displayable else {
            if mainFrame { fail(.restricted) }
            return .cancel
        }
        return .allow
    }

    public func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard view === webView, state == .loading else { return }
        if allows(webView.url) { state = .ready } else { fail(.restricted) }
    }

    public func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        guard view === webView else { return }
        fail(.loadFailed)
    }

    public func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                        withError error: Error) {
        guard view === webView else { return }
        fail(.loadFailed)
    }

    public func webViewDidClose(_ webView: WKWebView) {
        guard view === webView else { return }
        // Synchronously retire a pending verifier before asynchronous WebKit cleanup.
        verification?.cancel()
        state = .closed
        Task { await clear() }
    }

    public func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        webViewDidClose(webView)
    }
}
