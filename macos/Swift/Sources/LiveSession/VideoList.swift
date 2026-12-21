import Foundation

public struct VideoEntry: Decodable, Identifiable, Equatable {
    public let url, title: String
    public let invalid: Bool
    public var id: String { url }
}

public struct VideoSource: Decodable, Identifiable {
    public let key, label: String
    public var id: String { key }
}

public struct VideoList {
    public let handle = UUID().uuidString
    let url: String
    var revision: UUID?
    public internal(set) var presented = true
    var continuation: Task<Void, Never>?
    struct Loaded {
        var entries: [VideoEntry] = []
        var more = false
        var total: Int?
        var note = ""
    }
    var home = false
    public var canLoadSources: Bool { home && sources.count < 2 }
    public internal(set) var sources: [VideoSource] = []
    var pages: [String: Loaded] = [:]
    private var key: String { source?.key ?? "" }
    public var more: Bool { pages[key]?.more == true }
    public var total: Int? { pages[key]?.total }
    public internal(set) var loading = false
    public internal(set) var message = ""
    public internal(set) var source: VideoSource?
    public internal(set) var entries: [VideoEntry] {
        get { pages[key]?.entries ?? [] }
        set { pages[key, default: Loaded()].entries = newValue }
    }
    public internal(set) var selected: Set<String> = []
    public var orderedSelection: [VideoEntry] {
        var remaining = selected
        var result: [VideoEntry] = []
        for id in sources.isEmpty ? [key] : sources.map(\.key) {
            for entry in pages[id]?.entries ?? [] where !entry.invalid && remaining.remove(entry.url) != nil {
                result.append(entry)
            }
        }
        return result
    }
    mutating func accept(_ source: VideoSource, _ rows: [VideoEntry], total: Int?, more: Bool, note: String) {
        self.source = source
        pages[key, default: Loaded()].entries += rows
        pages[key]?.total = total
        pages[key]?.more = more
        message = entries.isEmpty && !more && note.isEmpty ? "列表中没有视频。" : note
        pages[key]?.note = message
    }
    public func filtered(_ query: String) -> [VideoEntry] {
        query.isEmpty ? entries : entries.filter { $0.title.localizedCaseInsensitiveContains(query) }
    }
    public var title: String { source?.label ?? (url == "mine" ? "我的 B 站收藏夹" : "B 站列表") }
}

struct ListRead {
    let id: Int
    let short, all: Bool
    var entries: [VideoEntry] = []
}

private struct ListDiagnostics: Decodable {
    let stage: String?
    let httpStatus, siteCode: Int?

    var suffix: String {
        let labels = ["account": "账号验证", "folders": "创建的收藏夹", "collected": "收藏的合集和收藏夹",
                      "later": "稍后再看", "posts": "投稿视频", "archives": "合集和系列",
                      "favorites": "收藏夹视频", "short": "短链接"]
        var details: [String] = []
        if let stage, let label = labels[stage] { details.append(label) }
        if let httpStatus, (100...599).contains(httpStatus) { details.append("HTTP \(httpStatus)") }
        if let siteCode, [-101, -105, -111, -351, -352, -353, -403, -404, -412, -509, -400,
                          401, 403, 412, 429, 11010, 53013].contains(siteCode) {
            details.append("站点码 \(siteCode)")
        }
        return details.isEmpty ? "" : "（" + details.joined(separator: " · ") + "）"
    }
}

extension WindowSession {
    func route(_ url: String, kind: String) {
        if !supportsLists, let address = URL(string: url), let host = address.host,
           AccountSite.forHost(host) == .bilibili,
           host == "space.bilibili.com" || host.hasSuffix("b23.tv") || host == "bili2233.cn"
            || ["/list/", "/medialist/", "/watchlater"].contains(where: address.path.hasPrefix) {
            notice = "当前引擎不支持 B 站列表，请更新应用或粘贴单个视频地址。"
            return
        }
        if kind != "mine", inputLogin != listLogin,
           !kind.isEmpty || URL(string: url)?.host.flatMap(AccountSite.forHost) == .bilibili {
            notice = "B 站登录已变化，请重新解析。"
            return
        }
        switch kind {
        case "":
            closeVideos()
            resolveAccount(url)
        case "short":
            stopReading()
            parsing = true
            readVideos(short: url)
        default:
            if kind == "mine" || kind == "watchlater" {
                guard useLogin else { notice = "请先勾选「使用登录」。"; return }
                guard accountsUnlocked else {
                    notice = accountSnapshot.lockState == .locked
                        ? "请先在「网站账号」中解锁。" : "请先在「网站账号」中登录 B 站。"
                    return
                }
                switch accountStates[.bilibili] {
                case .pending, .valid: break
                case .expired: notice = "B 站登录已失效，请重新登录。"; return
                case .unavailable: notice = "暂时无法验证 B 站账号，请检查网络后复查。"; return
                default: notice = "请先在「网站账号」中登录 B 站。"; return
                }
            }
            resolveAccount(url, listKind: kind)
        }
    }

    public func openMyVideos() {
        guard ready, !parsing else { return }
        guard supportsLists && supportsGrants else { notice = "请使用支持 B 站列表和登录的完整应用。"; return }
        discarded = false
        route("mine", kind: "mine")
    }

    func openVideos(_ url: String, kind: String, revision: UUID?) {
        if videoList?.url == url && videoList?.revision == revision { showVideos(); return }
        releaseVideos()
        videoList = VideoList(url: url, revision: revision, home: kind == "space")
        readVideos()
    }

    public func loadVideoSources() {
        stopReading()
        readVideos(key: "@sources")
    }

    public func switchVideos(_ key: String) {
        guard let source = videoList?.sources.first(where: { $0.key == key }) else { return }
        stopReading()
        if let loaded = videoList?.pages[key] {
            videoList?.source = source
            videoList?.message = loaded.note
        } else {
            readVideos(key: key)
        }
    }

    public func readVideos(all: Bool = false, short: String? = nil, key: String? = nil) {
        guard ready, listRead == nil, let url = short ?? videoList?.url else { return }
        var fields = ["url": url, "handle": videoList?.handle ?? UUID().uuidString]
        if short == nil { fields["key"] = key ?? videoList?.source?.key }
        fields["accessRevision"] = videoList?.revision?.uuidString
        guard let id = request("videoList", fields) else {
            if short != nil { parsing = false }
            notice = "无法打开列表，请检查链接。"
            return
        }
        listRead = ListRead(id: id, short: short != nil, all: all)
        if short == nil {
            videoList?.message = ""
            videoList?.loading = true
        }
    }

    func receiveList(_ data: Data) {
        if listRead?.short != true, let revision = videoList?.revision, !grants.current(.bilibili, revision) {
            releaseVideos()
            return
        }
        struct Page: Decodable {
            var event, code, url, kind, note: String?
            var source: VideoSource?
            var sources: [VideoSource]?
            var entries: [VideoEntry]?
            var count, total: Int?
            var more: Bool?
        }
        guard let page = try? JSONDecoder().decode(Page.self, from: data) else {
            stopReading()
            notice = "无法读取列表，请更新应用。"
            return
        }
        if page.event == nil && page.code == nil { return }
        if page.event == "list_items", let entries = page.entries {
            listRead?.entries += entries
            return
        }
        guard let read = listRead else { return }
        listRead = nil
        // Optional diagnostics must never prevent handling an expired grant.
        let diagnostics = page.code == nil ? nil : try? JSONDecoder().decode(ListDiagnostics.self, from: data)
        let detail = diagnostics?.suffix ?? ""
        if read.short {
            parsing = false
            if let url = page.url { route(url, kind: page.kind ?? "") }
            else { notice = "短链接无法打开，请粘贴原地址。" + detail }
            return
        }
        videoList?.loading = false
        guard let sources = page.sources, page.count == read.entries.count else {
            switch page.code {
            case "list_missing": videoList?.message = "列表不存在或已删除。"
            case "site_restricted": videoList?.message = "B 站限制访问，已停止读取。"
            case "access_denied" where diagnostics?.siteCode == -101:
                videoList?.message = "此请求需要登录。请在「网站账号」中登录 B 站，勾选「使用登录」后重新解析。"
            case "access_denied": videoList?.message = "没有权限查看此列表。"
            case "access_expired":
                releaseVideos()
                notice = "B 站登录已失效，请在「网站账号」中重新登录。" + detail
                return
            case "network_failed", "proxy_failed", "proxy_unsupported": videoList?.message = advice(page.code ?? "")
            default: videoList?.message = "读取失败，请检查网络后重试。"
            }
            videoList?.message += detail
            return
        }
        _ = request("confirmList", ["request": read.id])
        videoList?.sources = sources
        guard let source = page.source else {
            videoList?.message = page.note ?? ""
            return
        }
        videoList?.accept(source, read.entries, total: page.total, more: page.more == true, note: page.note ?? "")
        if read.all && page.more == true {
            videoList?.loading = true
            videoList?.continuation = Task { [weak self] in
                do { try await Task.sleep(for: .milliseconds(500)) } catch { return }
                guard !Task.isCancelled else { return }
                self?.readVideos(all: true)
            }
        }
    }

    public func stopReading() {
        videoList?.continuation?.cancel()
        videoList?.loading = false
        guard let read = listRead else { return }
        if read.short { parsing = false }
        listRead = nil
        videoList?.loading = false
        _ = request("stopList", [:])
    }

    func releaseVideos() {
        discardVideoBatch()
        videoList?.continuation?.cancel()
        if listRead?.short == true { parsing = false }
        if listRead != nil || videoList != nil { _ = request("stopList", ["release": true]) }
        listRead = nil
        videoList = nil
    }

    public func closeVideos() {
        stopReading()
        videoList?.presented = false
    }

    public func showVideos() { videoList?.presented = true }

    public enum VideoSelection { case all, none, invert }

    public func selectVideos(_ action: VideoSelection, matching query: String) {
        guard let list = videoList else { return }
        let joined = joinedVideoURLs
        let urls = list.filtered(query).filter { !$0.invalid && !joined.contains($0.url) }.map(\.url)
        switch action {
        case .all: videoList?.selected.formUnion(urls)
        case .none: videoList?.selected.subtract(urls)
        case .invert: videoList?.selected.formSymmetricDifference(urls)
        }
    }

    public func clearSelection() { videoList?.selected = [] }

    public func toggleVideo(_ entry: VideoEntry) {
        guard !entry.invalid, videoList?.entries.contains(entry) == true,
              !joinedVideoURLs.contains(entry.url) else { return }
        videoList?.selected.formSymmetricDifference([entry.url])
    }
}
