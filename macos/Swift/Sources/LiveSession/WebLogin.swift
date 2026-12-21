import Combine
import Foundation

/// Interactive Chrome-based login for sites requiring a real browser (Douyin, Xiaohongshu, X).
/// Uses an isolated browser profile managed by mac_auth.py. Only SiteAccounts can commit a result.
@MainActor
public final class WebLogin: ObservableObject {
    public enum State: Equatable {
        case initial, launching, waitingForBrowser, extracting, verifying, browserNotFound, failed, closed
    }

    @Published public private(set) var state: State = .initial
    @Published public private(set) var browserName: String = "Chrome"
    @Published public private(set) var detail: String = ""
    @Published public private(set) var outcome: AccountChange?

    public let site: AccountSite
    private let accounts: SiteAccounts
    private let auth: any AuthTransport
    private let profileRoot: URL
    private let pollPause: @Sendable () async throws -> Void
    private let now: @Sendable () -> Double
    private var operation: AccountOperation?
    private var watcher: Task<Void, Never>?
    private var extraction: Task<AccountChange, Never>?
    private var verification: Task<AccountChange, Never>?
    private var browserLaunched = false

    init(
        accounts: SiteAccounts,
        site: AccountSite,
        auth: any AuthTransport,
        profileRoot: URL,
        pollPause: @escaping @Sendable () async throws -> Void = { try await Task.sleep(for: .milliseconds(800)) },
        now: @escaping @Sendable () -> Double = { Date().timeIntervalSince1970 }
    ) {
        self.accounts = accounts
        self.site = site
        self.auth = auth
        self.profileRoot = profileRoot
        self.pollPause = pollPause
        self.now = now
    }

    public func start() async {
        guard state == .initial else { return }
        guard site == .douyin || site == .xiaohongshu || site == .x else {
            detail = "该站点不支持浏览器登录。"
            state = .failed
            return
        }
        state = .launching
        detail = ""
        outcome = nil
        guard let attempt = await accounts.begin(site) else {
            if state == .launching {
                detail = "当前无法安全保存此站登录。请先解锁账号或匿名使用。"
                state = .failed
            }
            return
        }
        guard state == .launching, !Task.isCancelled else {
            await accounts.cancel(attempt)
            return
        }
        operation = attempt
        let info = await auth.browserInfo(profileRoot: profileRoot)
        guard state == .launching, self.operation == attempt, !Task.isCancelled else {
            await cancel()
            return
        }
        guard info.available else {
            await accounts.cancel(attempt)
            operation = nil
            state = .browserNotFound
            return
        }
        if let selected = info.selected, !selected.isEmpty {
            browserName = selected
        }
        await launchBrowser(for: attempt)
    }

    public func reopen() async {
        guard !Task.isCancelled, state == .waitingForBrowser || state == .failed else { return }
        state = .launching
        watcher?.cancel()
        watcher = nil
        detail = ""
        outcome = nil
        let attempt: AccountOperation
        if let existing = operation {
            attempt = existing
        } else {
            let created = await accounts.begin(site)
            guard state == .launching, !Task.isCancelled else {
                if state == .launching { state = .failed }
                if let created { await accounts.cancel(created) }
                return
            }
            guard let created else {
                detail = "当前无法安全保存此站登录。"
                state = .failed
                return
            }
            operation = created
            attempt = created
        }
        await launchBrowser(for: attempt)
    }

    public func confirm() async -> AccountChange {
        if let existing = extraction {
            return await existing.value
        }
        guard state == .waitingForBrowser, operation != nil else { return .stale }
        return await finishAndExtract()
    }

    public func cancel() async {
        let previousState = state
        watcher?.cancel()
        watcher = nil
        extraction?.cancel()
        extraction = nil
        verification?.cancel()
        verification = nil
        let shouldClose = browserLaunched || previousState == .extracting || previousState == .waitingForBrowser
        browserLaunched = false
        state = .closed
        let attempt = operation
        operation = nil
        if let attempt {
            await accounts.cancel(attempt)
        }
        if shouldClose {
            _ = await auth.closeBrowser(profileRoot: profileRoot, browser: browserName)
        }
    }

    private func launchBrowser(for attempt: AccountOperation) async {
        // Persist suspension before opening Chrome so a cancelled re-login or app crash
        // mid-relogin can never cause 20-min silent refresh to overwrite the previous account.
        let prepared = await accounts.prepareBrowserLogin(attempt)
        guard state == .launching, operation == attempt, !Task.isCancelled else {
            if state == .launching { await cancel() }
            await accounts.cancel(attempt)
            return
        }
        guard prepared else {
            operation = nil
            state = .failed
            detail = "无法暂停自动刷新或登录已失效。请检查账号库权限并重新解锁。"
            await accounts.cancel(attempt)
            return
        }
        let opened = await auth.openBrowser(profileRoot: profileRoot, site: site)
        guard state == .launching, self.operation == attempt, !Task.isCancelled else {
            if opened.ok {
                _ = await auth.closeBrowser(profileRoot: profileRoot, browser: opened.browser ?? browserName)
            }
            return
        }
        guard opened.ok else {
            if opened.error == "not_found" || opened.error == "browser_not_found" {
                await accounts.cancel(attempt)
                operation = nil
                state = .browserNotFound
            } else {
                detail = opened.message ?? "未能启动独立浏览器，请重试或改用手动导入。"
                state = .failed
            }
            return
        }
        browserLaunched = true
        if let browser = opened.browser, !browser.isEmpty {
            browserName = browser
        }
        state = .waitingForBrowser
        startWatching()
    }

    private func startWatching() {
        watcher?.cancel()
        watcher = Task { [weak self] in
            var visiblePIDs: [Int32] = []
            var polls = 0
            while !Task.isCancelled {
                guard let self, self.state == .waitingForBrowser else { return }
                do {
                    try await self.pollPause()
                } catch {
                    return
                }
                guard !Task.isCancelled, self.state == .waitingForBrowser else { return }
                do {
                    // Recheck the profile on disappearance and every ~12 s in case a PID
                    // is reused. Cached PIDs alone can never authorize closing or reading.
                    polls += 1
                    if !visiblePIDs.isEmpty, !polls.isMultiple(of: 15), try self.auth.hasVisibleWindow(pids: visiblePIDs) {
                        if !self.detail.isEmpty { self.detail = "" }
                        continue
                    }
                    let status = try await self.auth.browserStatus(profileRoot: self.profileRoot, browser: self.browserName)
                    guard !Task.isCancelled, self.state == .waitingForBrowser else { return }
                    if !status.running && visiblePIDs.isEmpty {
                        // Allow ~4 s for Chromium to hand off to its main process. A failed
                        // launch must not silently import a previous browser session.
                        if polls < 5 { continue }
                        self.detail = "未检测到登录窗口。若已完成登录，请点「我已登录，读取保存」，否则请点「重新打开」。"
                        return
                    }
                    if status.running {
                        // A replacement process may not have created its first window yet.
                        if !visiblePIDs.contains(where: status.pids.contains) { visiblePIDs = [] }
                        let visible = try self.auth.hasVisibleWindow(pids: status.pids)
                        if visible { visiblePIDs = status.pids }
                        if visible || visiblePIDs.isEmpty {
                            if !self.detail.isEmpty { self.detail = "" }
                            continue
                        }
                    }
                    _ = await self.finishAndExtract()
                    return
                } catch {
                    guard !Task.isCancelled, self.state == .waitingForBrowser else { return }
                    if self.detail.isEmpty {
                        self.detail = "暂时无法确认窗口状态，正在重试。已完成登录时可点「我已登录，读取保存」。"
                    }
                }
            }
        }
    }

    private func finishAndExtract() async -> AccountChange {
        if let existing = extraction {
            return await existing.value
        }
        guard state == .waitingForBrowser, let op = operation else { return .stale }
        watcher?.cancel()
        watcher = nil
        state = .extracting
        detail = ""
        outcome = nil

        let task = Task<AccountChange, Never> { [weak self] in
            guard let self else { return .stale }
            // Gracefully close the isolated login browser so Chrome flushes its Cookie SQLite DB to disk.
            // Keep browserLaunched = true throughout .extracting so cancel() always cleans up any browser.
            let closed = await self.auth.closeBrowser(profileRoot: self.profileRoot, browser: self.browserName)
            guard self.state == .extracting, self.operation == op, !Task.isCancelled else { return .stale }

            let result = await self.auth.readBrowserCookies(
                profileRoot: self.profileRoot,
                sites: [self.site],
                browser: self.browserName
            )
            guard self.state == .extracting, self.operation == op, !Task.isCancelled else { return .stale }
            if closed && result.error != "browser_running" {
                self.browserLaunched = false
            }

            guard result.ok else {
                self.detail = result.message ?? "未能读取浏览器登录信息。请点击「重新打开」重试，或改用手动导入。"
                self.state = .failed
                self.outcome = .invalid
                return .invalid
            }

            let cookies = result.sites[self.site] ?? []
            let loggedIn = (result.hasLogin[self.site] ?? false)
                && cookies.contains(where: { $0.name == self.site.requiredCookie && !$0.value.isEmpty })
            guard loggedIn else {
                self.detail = "尚未检测到有效登录。请点「重新打开」继续登录，或改用手动导入。"
                self.state = .failed
                self.outcome = .invalid
                return .invalid
            }

            self.state = .verifying
            let browserLabel = result.browser ?? self.browserName
            let readAt = self.now()
            let check = Task {
                await self.accounts.complete(
                    op,
                    cookies: cookies,
                    source: .chrome,
                    browserName: browserLabel,
                    browserReadAt: readAt
                )
            }
            self.verification = check
            let change = await check.value
            self.verification = nil
            guard self.state == .verifying, self.operation == op, !Task.isCancelled else { return .stale }

            if change == .saved {
                self.operation = nil
                self.state = .closed
                self.outcome = .saved
                return .saved
            }

            self.operation = nil
            await self.accounts.cancel(op)
            self.detail = change == .unavailable
                ? "验证或保存未完成，请检查网络和权限后重试。"
                : "登录信息未能通过核验，请点「重新打开」重试或改用手动导入。"
            self.state = .failed
            self.outcome = change
            return change
        }
        extraction = task
        let result = await task.value
        if extraction == task {
            extraction = nil
        }
        return result
    }
}
