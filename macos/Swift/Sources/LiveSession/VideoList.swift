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
    let handle = UUID().uuidString
    let url: String
    var revision: UUID?
    public internal(set) var presented = true
    var continuation: Task<Void, Never>?
    public internal(set) var more = false
    public internal(set) var total: Int?
    public internal(set) var loading = false
    public internal(set) var message = ""
    public internal(set) var source: VideoSource?
    public internal(set) var entries: [VideoEntry] = []
    public internal(set) var selected: Set<String> = []
    public var orderedSelection: [VideoEntry] { entries.filter { selected.contains($0.url) && !$0.invalid } }
    public func filtered(_ query: String) -> [VideoEntry] {
        query.isEmpty ? entries : entries.filter { $0.title.localizedCaseInsensitiveContains(query) }
    }
    public var title: String { source?.label ?? "B 站列表" }
}

struct ListRead {
    let id: Int
    let short, all: Bool
    var entries: [VideoEntry] = []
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
        switch kind {
        case "": resolveAccount(url)
        case "short":
            stopReading()
            parsing = true
            readVideos(short: url)
        default:
            if videoList?.url == url { showVideos(); return }
            releaseVideos()
            videoList = VideoList(url: url)
            readVideos()
        }
    }

    public func readVideos(all: Bool = false, short: String? = nil) {
        guard ready, listRead == nil, let url = short ?? videoList?.url else { return }
        var fields = ["url": url, "handle": videoList?.handle ?? UUID().uuidString]
        if short == nil { fields["key"] = videoList?.source?.key }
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
        struct Page: Decodable {
            var event, code, url, kind, note: String?
            var source: VideoSource?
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
        if read.short {
            parsing = false
            if let url = page.url { route(url, kind: page.kind ?? "") }
            else { notice = "短链接无法打开，请粘贴原地址。" }
            return
        }
        videoList?.loading = false
        guard let source = page.source, page.count == read.entries.count else {
            switch page.code {
            case "list_missing": videoList?.message = "列表不存在或已删除。"
            case "site_restricted": videoList?.message = "B 站限制访问，已停止读取。"
            case "access_denied": videoList?.message = "没有权限查看此列表。"
            case "access_expired": videoList?.message = "请在网站账号中检查 B 站登录。"
            default: videoList?.message = "读取失败，请检查网络后重试。"
            }
            return
        }
        _ = request("confirmList", ["request": read.id])
        if videoList?.source == nil { videoList?.source = source }
        videoList?.entries += read.entries
        videoList?.total = page.total
        videoList?.more = page.more == true
        videoList?.message = page.note ?? ""
        if videoList?.entries.isEmpty == true && page.more != true && page.note?.isEmpty != false {
            videoList?.message = "列表中没有视频。"
        }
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
