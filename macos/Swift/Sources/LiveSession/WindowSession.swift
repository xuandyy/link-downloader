import Foundation
import Combine
import MediaClient

public struct ResultCard: Identifiable {
    public let id = UUID()
    public let item: MediaItem
    public internal(set) var formatID: String
    public internal(set) var expired = false
    public internal(set) var customName: String?
    public var format: MediaItem.Format? { item.formats.first { $0.formatId == formatID } }
    public var validName: Bool {
        guard let customName else { return true }
        let name = customName.trimmingCharacters(in: .whitespaces)
        let forbidden = CharacterSet.controlCharacters.union(CharacterSet(charactersIn: "/:\\"))
        return !name.isEmpty && !name.hasPrefix(".") && name.utf8.count <= 200
            && name.rangeOfCharacter(from: forbidden) == nil
    }
    public internal(set) var cover: Data?
    var revision: UUID?
    let source: String
    let parseID: Int
    var parseCompleted = false
}

public enum DownloadStatus: String {
    case submitting, accepted, downloading, processing, pausing, cancelling
    case paused, delivered, incomplete, failed, cancelled, unknown
}

public struct DownloadTask: Identifiable {
    public internal(set) var id = UUID()
    public internal(set) var deliveredAt: Date?
    public internal(set) var reconciling = false
    public internal(set) var jobID, attemptID, basename: String?
    var version = 0
    var accessSite: String?
    var videoURL: String?
    public var loginRequired: Bool { accessSite != nil }
    public let cardID: UUID
    public let title: String
    public let formatID: String
    public let label: String
    public internal(set) var directory: URL
    var directoryIdentity: DirectoryIdentity
    public internal(set) var needsRestart = false
    public internal(set) var needsSource = false
    public internal(set) var size: Int64?
    public var canResume: Bool { jobID != nil && [.paused, .failed].contains(status) }

    mutating func requireRecovery(_ code: String?) {
        if code == "source_required" { needsSource = true }
        if code == "restart_required" || code == "inspect_required" { needsRestart = true }
    }
    public internal(set) var status: DownloadStatus = .submitting
    public internal(set) var message = ""
    public internal(set) var progress, post, postETA, speed, eta: Double?
    public internal(set) var downloaded, total: Int64?
    public internal(set) var path, stage: String?
    public var canPause: Bool { jobID != nil && !reconciling && [.accepted, .downloading].contains(status) }
    public var canCancel: Bool {
        if status == .paused || status == .failed { return jobID != nil }
        return [.accepted, .downloading, .processing].contains(status) && stage != "saving"
    }
    public var active: Bool { [.submitting, .accepted, .downloading, .processing, .pausing, .cancelling].contains(status) }
    public internal(set) var subtitles = false
    public internal(set) var subtitleResults: [SubtitleResult] = []
    var receipt: FileIdentity?
    var sha256: Data?
    public internal(set) var canRetry = false
}

@MainActor
public final class WindowSession: ObservableObject {
    @Published public internal(set) var videoList: VideoList?
    @Published public internal(set) var videoBatch: VideoBatch?
    private var videoItems: [ResultCard] = []
    var resultSlots: Int { 64 - retained.count }
    var listRead: ListRead?
    var inputLogin: UUID?
    var listLogin: UUID? { useLogin ? accountSnapshot.sites[.bilibili]?.revision : nil }
    var supportsLists = false
    @Published public var saveSubtitles = false
    @Published public private(set) var supportsSubtitles = false
    @Published public var input = ""
    @Published public var duplicate: DownloadTask?
    @Published public internal(set) var directory: URL
    @Published public internal(set) var ready = false
    @Published public internal(set) var disconnected = false
    @Published public internal(set) var parsing = false
    @Published public internal(set) var notice = ""
    @Published public internal(set) var batch: DownloadBatch?
    public var batchSummary: String { batch?.summary ?? "" }
    @Published public internal(set) var cards: [ResultCard] = []
    @Published public internal(set) var tasks: [DownloadTask] = []
    @Published public internal(set) var focusCard: UUID?
    public var activeCount: Int { tasks.filter(\.active).count }

    // 通知只接收提交和终态，不传媒体信息。主动退出时不再打扰用户。
    public var onDownloadStatus: ((UUID, DownloadStatus) -> Void)?

    func reportDownload(_ task: DownloadTask) {
        if closing.isEmpty { onDownloadStatus?(task.id, task.status) }
    }

    var requestIDToTask: [Int: UUID] = [:]
    var cancellations: [Int: (UUID, DownloadStatus)] = [:]
    var engineTasks: [String: UUID] = [:]
    var pendingAttempts: [Int: DownloadTask] = [:]
    var preparingAttempts = [UUID: Task<Void, Never>]()
    var historyRequest: (id: Int, action: HistoryAction)?
    @Published public internal(set) var history: [DownloadTask] = []
    @Published public internal(set) var historyBusy = false
    @Published public internal(set) var historyError = ""
    @Published var historyCursor: String?
    var jobsRequest: Int?
    @Published var jobsCursor: String?
    @Published public internal(set) var loadingJobs = false
    @Published public internal(set) var jobsError = ""
    let defaultFolder: URL
    let library: URL?
    let allowLoopbackSamples: Bool
    var preferences: LibrarySettings?
    var settingsRequest: Int?
    var refreshingSettings = false
    var startupError: String?
    var chosenDirectory: DirectoryIdentity?
    @Published public internal(set) var savingSettings = false
    @Published public internal(set) var settingsMessage = ""
    var presentFile: (URL, Bool) -> Bool = WindowSession.showFile
    struct FileCheck: Hashable {
        let task: UUID
        let path: String
    }
    var checkingFiles: [FileCheck: Task<Bool, Never>] = [:]
    let grants: SessionGrants
    public let accounts: SiteAccounts
    @Published public private(set) var accountSnapshot = AccountSnapshot(lockState: .unavailable, sites: [:])
    public var accountsUnlocked: Bool { accountSnapshot.lockState == .unlocked }
    var accountStates: [AccountSite: AccountStatus] { accountSnapshot.sites.mapValues(\.status) }
    @Published public var useLogin = true {
        didSet {
            if oldValue != useLogin, videoList != nil { releaseVideos() }
        }
    }
    @Published public private(set) var supportsGrants = false
    private var resolvingAccount: Task<Void, Never>?
    private var browserRefreshLoop: Task<Void, Never>?
    private var bilibiliRefreshLoop: Task<Void, Never>?
    private weak var activeWebLogin: WebLogin?
    var hasActiveWebLogin: Bool {
        guard let login = activeWebLogin else { return false }
        return login.state != .closed && login.state != .initial && login.state != .browserNotFound
    }
    var parseRevision: UUID?
    let root: URL
    public convenience init(root: URL, directory: URL? = nil, downloadsFolder: URL? = nil,
                            library: URL? = nil, allowLoopbackSamples: Bool = false) {
        self.init(root: root, directory: directory, downloadsFolder: downloadsFolder,
                  library: library, allowLoopbackSamples: allowLoopbackSamples, auth: nil)
    }

    init(root: URL, directory: URL? = nil, downloadsFolder: URL? = nil,
         library: URL? = nil, allowLoopbackSamples: Bool = false, auth: (any AuthTransport)?) {
        let grants = SessionGrants()
        self.grants = grants
        let storage = library.map { $0.deletingLastPathComponent()
            .appendingPathComponent($0.lastPathComponent + ".accounts", isDirectory: true) }
        let resolvedAuth: (any AuthTransport)?
        if let auth {
            resolvedAuth = auth
        } else if library != nil,
                  FileManager.default.fileExists(atPath: root.appendingPathComponent("macos/engine/mac_auth.py").path) {
            resolvedAuth = PythonAuthTransport(root: root)
        } else {
            resolvedAuth = nil
        }
        self.accounts = SiteAccounts(directory: storage, verify: { site, cookies in
            await LoginService.verify(site, cookies)
        }, didRevoke: { site, version in grants.revoke(site.rawValue, version) }, auth: resolvedAuth)
        self.library = library
        self.allowLoopbackSamples = allowLoopbackSamples
        self.root = root
        let url = directory ?? (downloadsFolder ?? URL.downloadsDirectory)
            .appendingPathComponent("链接解析下载器", isDirectory: true)
        defaultFolder = url
        self.directory = url
        grants.onRevoke = { [weak self] version in
            guard let self, self.videoList?.revision == version else { return }
            self.releaseVideos()
            self.notice = "B 站登录已变化，请重新打开列表。"
        }
    }

    public func makeLoginCode(mode: BilibiliLoginMode = .tv) -> LoginCode {
        LoginCode(accounts: accounts, mode: mode, auth: accounts.authTransport)
    }

    public func makeWebLogin(site: AccountSite) -> WebLogin? {
        guard let auth = accounts.authTransport, let profileRoot = accounts.browserProfileRoot,
              site == .douyin || site == .xiaohongshu || site == .x else { return nil }
        let login = WebLogin(accounts: accounts, site: site, auth: auth, profileRoot: profileRoot)
        activeWebLogin = login
        return login
    }

    private var connection: EngineConnection?
    private var closing: [() -> Void] = []
    private var shutdownConfirmed = false
    @Published public private(set) var shutdownIssue: String?
    private var sequence = 100
    private var resolveID: Int?
    var discarded = false
    private var covers: [Int: UUID] = [:]
    private var retained: [UUID] = []
    private var parseID: Int?
    private var source = ""
    private var inserted = 0

    public func start() {
        guard connection == nil else { return }
        disconnected = false
        notice = "正在启动媒体引擎…"
        supportsSubtitles = false
        let engine = EngineConnection()
        connection = engine
        startupError = nil
        shutdownConfirmed = false
        shutdownIssue = nil
        engine.run(root: root, library: library, allowLoopbackSamples: allowLoopbackSamples) { [weak self] line in
            guard let self, self.connection === engine else { return }
            if let line {
                self.receive(line)
            } else {
                // Losing the engine also dismisses the login sheet. Invalidate
                // its preview and outstanding checks before allowing a restart.
                self.ready = false
                Task {
                    await self.accounts.cancelPendingLogins()
                    guard self.connection === engine else { return }
                    self.stopped()
                }
            }
        }
    }

    public func shutdown(_ completion: @escaping () -> Void) {
        stopBackgroundRefresh()
        for check in checkingFiles.values { check.cancel() }
        checkingFiles.removeAll()
        let webLogin = activeWebLogin
        activeWebLogin = nil
        guard let connection else {
            Task {
                await webLogin?.cancel()
                await accounts.cancelPendingLogins()
                completion()
            }
            return
        }
        releaseVideos()
        ready = false
        closing.append(completion)
        if closing.count == 1 {
            shutdownIssue = nil
            // Keep the pipe open so a rejected save can be retried without
            // dropping the writer lock or replaying any download.
            // Retire login attempts before waiting for the job queue. Existing
            // grants must remain usable until active downloads finish pausing.
            Task {
                await webLogin?.cancel()
                await accounts.cancelPendingLogins()
                guard self.connection === connection, !closing.isEmpty else { return }
                connection.write(Data(#"{"id":23,"method":"shutdown","params":{}}"#.utf8))
            }
        }
    }

    private func shutdownReply(_ frame: [String: Any]) {
        guard let error = frame["error"] as? [String: Any] else {
            // MediaClient emits the acknowledgment only after confirmed process exit.
            shutdownConfirmed = true
            return
        }
        let jobs = Set(error["jobIds"] as? [String] ?? [])
        let affected = tasks.filter { $0.jobID.map(jobs.contains) == true }
        var issue = "未能确认保存，请检查可用空间和权限后重试。"
        for task in affected { issue += "\n" + task.title + " · " + task.label }
        if jobs.count > affected.count {
            issue += "\n另有 \(jobs.count - affected.count) 个未显示的任务。"
        }
        shutdownIssue = issue
        notice = issue
        ready = true
        completeShutdownRequest()
    }

    private func completeShutdownRequest() {
        let callbacks = closing
        closing.removeAll()
        callbacks.forEach { $0() }
    }

    private func stopped() {
        stopBackgroundRefresh()
        if let webLogin = activeWebLogin {
            activeWebLogin = nil
            Task { await webLogin.cancel() }
        }
        resolvingAccount?.cancel()
        resolvingAccount = nil
        supportsGrants = false
        grants.attach(nil)
        connection = nil
        ready = false
        releaseVideos()
        supportsLists = false
        parsing = false
        parseID = nil
        resolveID = nil
        duplicate = nil
        batch?.disconnect()
        requestIDToTask.removeAll()
        pendingAttempts.removeAll()
        for attempt in preparingAttempts.values { attempt.cancel() }
        preparingAttempts.removeAll()
        engineTasks.removeAll()
        cancellations.removeAll()
        covers.removeAll()
        retained.removeAll()
        for i in cards.indices {
            cards[i].expired = true
            cards[i].cover = nil
        }
        invalidateRetries()
        for i in tasks.indices where tasks[i].active {
            tasks[i].status = .unknown
            tasks[i].message = advice("unknown_outcome")
            reportDownload(tasks[i])
        }
        disconnected = closing.isEmpty || !shutdownConfirmed
        if disconnected && (!closing.isEmpty || preferences != nil) {
            shutdownIssue = "媒体引擎未正常退出，无法确认任务是否已保存。请重启引擎，核对下载和历史。"
        }
        savingSettings = false
        settingsRequest = nil
        jobsRequest = nil
        resetHistory()
        loadingJobs = false
        if disconnected { notice = startupError ?? shutdownIssue ?? "媒体引擎已断开，请检查环境后重启引擎。" }
        completeShutdownRequest()
    }

    func nextID() -> Int {
        sequence += 1
        return sequence
    }

    func send(_ data: Data?) -> Bool {
        guard ready, let connection, let data, data.count < 1_048_576 else { return false }
        connection.write(data)
        return true
    }

    func request(_ method: String, _ params: [String: Any]) -> Int? {
        let id = nextID()
        let data = try? JSONSerialization.data(withJSONObject: ["method": method, "params": params, "id": id])
        return send(data) ? id : nil
    }

    public func parse() {
        guard ready, !parsing else { return }
        guard let id = request("resolve", ["text": input, "lists": supportsLists]) else {
            notice = "输入过长，请只粘贴一个链接。"
            return
        }
        inputLogin = listLogin
        resolveID = id
        discarded = false
        parsing = true
        notice = "正在解析…"
    }

    public func reparse(_ card: ResultCard) {
        guard ready, !parsing, cards.contains(where: { $0.id == card.id && $0.expired }) else { return }
        discarded = false
        resolveAccount(card.source)
    }

    func begin(_ url: String, revision: UUID? = nil) {
        // A URL can yield several items. Only reuse a whole successful parse.
        if let first = cards.first(where: { $0.source == url && $0.revision == revision }), first.parseCompleted,
           !cards.contains(where: { $0.parseID == first.parseID && $0.expired }) {
            notice = "已有解析结果，已定位到原卡片。"
            focusCard = first.id
            return
        }
        guard videoBatch == nil || resultSlots > 0 else {
            notice = parseError("list_capacity")
            return
        }
        source = url
        inserted = 0
        parsing = true
        if videoBatch?.running != true { notice = "正在解析…" }
        discarded = false
        parseRevision = revision
        var fields: [String: Any] = ["url": url]
        if videoBatch != nil { fields["listLimit"] = resultSlots }
        fields["accessRevision"] = revision?.uuidString
        parseID = request("parse", fields)
        if parseID == nil { finishParsing(code: "invalid_request") }
    }

    public func clear() {
        releaseVideos()
        for card in cards where !card.expired { _ = request("release", ["resultId": card.item.resultId]) }
        discarded = parsing
        retained.removeAll()
        covers.removeAll()
        cards.removeAll()
        batch?.hideSummary()
        invalidateRetries()
        duplicate = nil
        focusCard = nil
        notice = "已清空解析结果，下载任务保留。"
    }

    private func resolved(_ frame: [String: Any]) {
        resolveID = nil
        parsing = false
        guard !discarded else { return }
        guard let url = (frame["result"] as? [String: String])?["url"] else {
            let code = (frame["error"] as? [String: Any])?["code"] as? String
            finishParsing(code: code ?? "invalid_request")
            return
        }
        notice = ""
        route(url, kind: (frame["result"] as? [String: String])?["kind"] ?? "")
    }

    func resolveAccount(_ url: String, listKind: String? = nil) {
        let accountURL = listKind == "mine" ? "https://api.bilibili.com" : url
        guard accountsUnlocked, useLogin, let host = URL(string: accountURL)?.host,
              let site = AccountSite.forHost(host), let state = accountStates[site],
              state != .signedOut, state != .clearFailed, state != .clearUnrecorded else {
            if let listKind { openVideos(url, kind: listKind, revision: nil) }
            else { begin(url) }
            return
        }
        guard supportsGrants else {
            notice = "引擎不支持登录，请关闭使用登录后匿名解析。"
            return
        }
        let revision = listKind == nil ? nil : accountSnapshot.sites[site]?.revision
        parsing = true
        resolvingAccount = Task {
            let grant = await prepareGrant(for: site, expecting: revision)
            guard !Task.isCancelled, ready else { return }
            parsing = false
            guard !discarded else { return }
            guard let grant else {
                notice = "本站登录暂不可用。请复查登录，或关闭使用登录后匿名解析。"
                return
            }
            if let listKind {
                guard useLogin, grants.current(.bilibili, grant.version) else { return }
                openVideos(url, kind: listKind, revision: grant.version)
            } else { begin(url, revision: grant.version) }
        }
    }

    func prepareGrant(for site: AccountSite, expecting revision: UUID? = nil) async -> AccountAuthorization? {
        guard let engine = connection, ready, !Task.isCancelled else { return nil }
        if !hasActiveWebLogin {
            if await accounts.needsBrowserRefresh(site) {
                _ = await accounts.refreshBrowserSites(force: false)
                await reloadAccountStatesOnly()
            } else if site == .bilibili, await accounts.needsBilibiliRefresh() {
                guard !Task.isCancelled, connection === engine, ready else { return nil }
                // The site may already have invalidated the old token. Cancelling
                // a job must not interrupt the account's own rotation and writeback.
                _ = await Task { [accounts] in await accounts.refreshBilibili(force: false) }.value
                await reloadAccountStatesOnly()
            }
        }
        guard ready, !Task.isCancelled, let grant = await accounts.authorization(site),
              revision == nil || revision == grant.version,
              connection === engine, ready, !Task.isCancelled, await grants.install(site.rawValue, grant) else { return nil }
        return grant
    }

    private var snapshotRequest = 0
    private func reloadAccountStatesOnly() async {
        snapshotRequest += 1
        let request = snapshotRequest
        let result = await accounts.snapshot()
        if request == snapshotRequest {
            accountSnapshot = result
            if let revision = videoList?.revision,
               !accountsUnlocked || !grants.current(.bilibili, revision) { releaseVideos() }
        }
    }

    public func refreshAccounts() async {
        await reloadAccountStatesOnly()
        updateBackgroundRefresh()
    }

    private func updateBackgroundRefresh() {
        guard accountsUnlocked, ready, accounts.authTransport != nil else {
            stopBackgroundRefresh()
            return
        }
        if browserRefreshLoop == nil {
            browserRefreshLoop = Task { [weak self] in
                // Non-blocking check on unlock if cookies are already >= 20 min old.
                if let self, !Task.isCancelled, self.accountsUnlocked, self.ready, self.useLogin, !self.hasActiveWebLogin {
                    if await self.accounts.refreshBrowserSites(force: false) {
                        await self.reloadAccountStatesOnly()
                    }
                }
                while !Task.isCancelled {
                    do {
                        try await Task.sleep(for: .seconds(Int(SiteAccounts.browserRefreshInterval)))
                    } catch {
                        return
                    }
                    guard let self, !Task.isCancelled, self.accountsUnlocked, self.ready else { return }
                    guard self.useLogin, !self.hasActiveWebLogin else { continue }
                    if await self.accounts.refreshBrowserSites(force: false) {
                        await self.reloadAccountStatesOnly()
                    }
                }
            }
        }
        if bilibiliRefreshLoop == nil {
            bilibiliRefreshLoop = Task { [weak self] in
                // Non-blocking startup/unlock check matching upstream app/bili_mixin.py.
                if let self, !Task.isCancelled, self.accountsUnlocked, self.ready, self.useLogin {
                    let current = await self.accounts.status(.bilibili)
                    if current != .signedOut && current != .clearFailed && current != .clearUnrecorded && current != .expired {
                        _ = await self.accounts.refreshBilibili(force: false)
                        await self.reloadAccountStatesOnly()
                    }
                }
                while !Task.isCancelled {
                    do {
                        try await Task.sleep(for: .seconds(Int(SiteAccounts.bilibiliRefreshInterval)))
                    } catch {
                        return
                    }
                    guard let self, !Task.isCancelled, self.accountsUnlocked, self.ready else { return }
                    guard self.useLogin else { continue }
                    let current = await self.accounts.status(.bilibili)
                    guard current != .signedOut && current != .clearFailed && current != .clearUnrecorded && current != .expired else {
                        continue
                    }
                    _ = await self.accounts.refreshBilibili(force: false)
                    await self.reloadAccountStatesOnly()
                }
            }
        }
    }

    private func stopBackgroundRefresh() {
        browserRefreshLoop?.cancel()
        browserRefreshLoop = nil
        bilibiliRefreshLoop?.cancel()
        bilibiliRefreshLoop = nil
    }

    public func select(_ card: ResultCard, formatID: String) {
        guard let index = cards.firstIndex(where: { $0.id == card.id }),
              !cards[index].expired, card.item.select(formatId: formatID) != nil else { return }
        cards[index].formatID = formatID
    }

    private func receive(_ data: Data) {
        guard let frame = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
        let id = frame["id"] as? Int
        if id == 23, frame["event"] == nil, !closing.isEmpty {
            shutdownReply(frame)
        } else if let id, id == historyRequest?.id {
            receiveHistory(data, error: (frame["error"] as? [String: Any])?["code"] as? String)
        } else if let id, id == jobsRequest {
            receiveJobs(data, error: (frame["error"] as? [String: Any])?["code"] as? String)
        } else if let id, let (task, previous) = cancellations.removeValue(forKey: id) {
            finishStop(task, previous: previous, data: data,
                       error: (frame["error"] as? [String: Any])?["code"] as? String)
        } else if let id, let card = covers[id] {
            if frame["event"] as? String == "cover" || frame["error"] != nil {
                covers[id] = nil
                guard let i = cards.firstIndex(where: { $0.id == card && !$0.expired }),
                      frame["resultId"] as? String == cards[i].item.resultId,
                      let payload = frame["data"] as? String, let bytes = Data(base64Encoded: payload),
                      bytes.count <= 512 * 1024 else { return }
                cards[i].cover = bytes
            }
        } else if frame["event"] as? String == "task" || id.flatMap({ requestIDToTask[$0] }) != nil {
            receiveDownload(data)
        } else if let id, id == listRead?.id {
            if let error = frame["error"] as? [String: Any],
               let payload = try? JSONSerialization.data(withJSONObject: error) {
                receiveList(payload)
            } else { receiveList(data) }
        } else if let id, id == resolveID {
            resolved(frame)
        } else if id == 17, frame["event"] == nil, closing.isEmpty {
            let hello = frame["result"] as? [String: Any]
            supportsLists = (hello?["capabilities"] as? [String])?.contains("videoListsV1") == true
            guard library != nil else { ready = true; notice = ""; return }
            guard let capabilities = hello?["capabilities"] as? [String],
                  capabilities.contains("jobsV1"), hello?["credentials"] as? Bool == false else {
                startupError = "媒体引擎版本不支持任务资料，请换用完整的应用副本。"
                connection?.finish()
                return
            }
            supportsGrants = capabilities.contains("sessionGrantsV1") && connection?.channel != nil
            if supportsGrants { grants.attach(connection?.channel) }
            supportsSubtitles = capabilities.contains("subtitlesV1")
            notice = "正在读取任务资料…"
            connection?.write(Data(#"{"id":18,"method":"openLibrary","params":{}}"#.utf8))
        } else if let id, id == 18 || id == settingsRequest, closing.isEmpty {
            let error = (frame["error"] as? [String: Any])?["code"] as? String
            if id == 18, let error {
                startupError = advice(error)
                connection?.finish()
                return
            }
            receiveSettings(data, error: error, opening: id == 18)
        } else if let id, id == parseID, let event = try? JSONDecoder().decode(ParseEvent.self, from: data) {
            switch event {
            case .accepted: break
            case let .item(_, item):
                guard !discarded, let first = item.formats.first else {
                    _ = request("release", ["resultId": item.resultId])
                    return
                }
                let card = ResultCard(item: item, formatID: first.formatId, revision: parseRevision, source: source, parseID: id)
                if videoBatch?.running == true { videoItems.append(card) }
                else { insert(card) }
            case let .finished(_, count, code):
                let incomplete = videoBatch?.running == true && videoItems.count != count
                finishParsing(code: code ?? (count == 0 || incomplete ? "empty" : nil))
            case let .rejected(_, code):
                finishParsing(code: code)
            }
        }
    }

    private func insert(_ card: ResultCard) {
        // The engine evicts the oldest result when its 64 slots are full.
        if resultSlots == 0, let i = cards.firstIndex(where: { $0.id == retained.first }) {
            expire(i)
        }
        retained.append(card.id)
        cards.insert(card, at: inserted)
        if card.item.hasCover == true, let id = request("cover", ["resultId": card.item.resultId]) {
            covers[id] = card.id
        }
        if inserted == 0 { focusCard = card.id }
        inserted += 1
    }

    func discardVideoParse() {
        discarded = true
        for card in videoItems { _ = request("release", ["resultId": card.item.resultId]) }
        videoItems.removeAll()
    }

    func expire(_ index: Int) {
        let id = cards[index].id
        retained.removeAll { $0 == id }
        cards[index].expired = true
        cards[index].cover = nil
        invalidateRetries(for: id)
    }

    private func invalidateRetries(for cardID: UUID? = nil) {
        for i in tasks.indices where tasks[i].canRetry && (cardID == nil || tasks[i].cardID == cardID) {
            tasks[i].canRetry = false
        }
    }

    private func finishParsing(code: String?) {
        let completedID = parseID
        parsing = false
        parseID = nil
        guard !discarded else { return }
        let batch = videoBatch?.running == true
        let results = videoItems
        videoItems.removeAll()
        if let code {
            if batch {
                for card in results { _ = request("release", ["resultId": card.item.resultId]) }
                finishVideo(code: code, cards: [])
            } else { notice = parseError(code) }
            return
        }
        results.forEach(insert)
        if let completedID {
            for i in cards.indices where cards[i].parseID == completedID {
                cards[i].parseCompleted = true
            }
        }
        // A refreshed playlist need not contain the same items or formats.
        // Keep accepted tasks attached to their original cards.
        var refreshed = false
        for i in cards.indices where cards[i].parseID != completedID && cards[i].source == source {
            refreshed = true
            if !cards[i].expired {
                _ = request("release", ["resultId": cards[i].item.resultId])
                expire(i)
            }
        }
        if batch { finishVideo(code: nil, cards: results) }
        else { notice = "解析完成，共 \(inserted) 项。" + (refreshed ? "请重新确认格式后下载。" : "") }
    }

    func parseError(_ code: String) -> String {
        switch code {
        case "list_capacity": return "可用解析位置不足，请先释放已处理结果再试。"
        case "no_link": return "未找到链接，请粘贴一个网址或单独的 BV 号。"
        case "unsupported_url": return "不支持此类型，请使用 HTTP 或 HTTPS 网址。"
        case "multiple_links": return "发现多个链接，请一次只提交一个。"
        case "empty", "empty_result": return "没有可下载的格式，请换一个链接。"
        case "timeout": return "解析超时，请检查网络后重试。"
        case "busy": return "引擎忙，请稍后重试。"
        case "access_expired", "access_denied", "share_required", "selection_changed", "proxy_failed", "proxy_unsupported", "network_failed", "site_restricted":
            return advice(code)
        default: return "解析失败，请检查链接是否支持匿名访问。"
        }
    }
}
