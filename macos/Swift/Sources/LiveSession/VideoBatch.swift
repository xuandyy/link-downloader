import Foundation

// Match the list's canonical work URL. Keep explicit episodes distinct and
// never retain share parameters or account information on a download task.
func videoURL(_ raw: String) -> String? {
    guard let url = URLComponents(string: raw), let host = url.host,
          AccountSite.forHost(host) == .bilibili else { return nil }
    let path = url.path.split(separator: "/")
    guard path.count == 2, path[0] == "video" else { return nil }
    let base = "https://www.bilibili.com/video/\(path[1])/"
    if let page = url.queryItems?.first(where: { $0.name == "p" })?.value.flatMap(Int.init), page > 0 {
        return base + "?p=\(page)"
    }
    return base
}

public struct VideoBatch {
    public struct Row: Identifiable {
        public let id = UUID()
        public let entry: VideoEntry
        public fileprivate(set) var status = "待解析"
        public fileprivate(set) var canRetry = false
        fileprivate var cardID: UUID?
        fileprivate var request: Int?
    }

    public fileprivate(set) var rows: [Row]
    public var download: Bool { destination != nil }
    fileprivate let destination: DirectoryIdentity?
    fileprivate let directory: URL
    fileprivate let subtitles: Bool
    public fileprivate(set) var message = ""
    public var running: Bool { current != nil }
    public var canResume: Bool { !running && next < rows.count }
    fileprivate let revision: UUID?
    fileprivate var next = 0
    fileprivate var current: Int?
}

extension WindowSession {
    private var parsedVideoURLs: Set<String> {
        var urls = Set(cards.lazy.filter { !$0.expired && $0.parseCompleted }.compactMap { videoURL($0.source) })
        urls.formUnion(tasks.compactMap(\.videoURL))
        return urls
    }

    public var joinedVideoURLs: Set<String> {
        var urls = parsedVideoURLs
        if let batch = videoBatch {
            urls.formUnion(batch.rows.dropFirst(batch.next).map(\.entry.url))
        }
        return urls
    }

    public func joinVideos(download: Bool) {
        guard ready, !parsing, let list = videoList, videoBatch?.canResume != true else { return }
        var joined = joinedVideoURLs
        let rows = list.orderedSelection.compactMap { entry -> VideoBatch.Row? in
            guard joined.insert(videoURL(entry.url) ?? entry.url).inserted else { return nil }
            return VideoBatch.Row(entry: entry)
        }
        guard !rows.isEmpty else { return }
        let destination = download && !savingSettings ? prepare(directory) : nil
        guard !download || destination != nil else { return }
        closeVideos()
        videoList?.selected = []
        videoBatch = VideoBatch(rows: rows, destination: destination, directory: directory,
                                subtitles: saveSubtitles, revision: list.revision)
        resumeVideoBatch()
    }

    public func resumeVideoBatch() {
        guard ready, !parsing, let batch = videoBatch, batch.canResume else { return }
        let parsed = parsedVideoURLs
        for i in batch.next..<batch.rows.count {
            let url = batch.rows[i].entry.url
            if parsed.contains(videoURL(url) ?? url) {
                videoBatch?.rows[i].status = "跳过，已有结果"
                videoBatch?.next = i + 1
            } else {
                parseVideo(i)
                return
            }
        }
        videoBatch?.message = ""
    }

    public func retryVideo(_ row: VideoBatch.Row) {
        guard ready, !parsing, let batch = videoBatch,
              let i = batch.rows.firstIndex(where: { $0.id == row.id }), batch.rows[i].canRetry else { return }
        if let id = batch.rows[i].cardID {
            guard canSubmitVideo(batch) else { return }
            guard let card = cards.first(where: { $0.id == id && !$0.expired }),
                  let task = latest(card), task.canRetry, card.customName == nil,
                  card.formatID == card.item.formats.first?.formatId else {
                videoBatch?.rows[i].status = "选择已变，请在卡片上确认"
                videoBatch?.rows[i].canRetry = false
                return
            }
            retry(task)
        } else if !parsedVideoURLs.contains(videoURL(row.entry.url) ?? row.entry.url) {
            parseVideo(i)
        }
    }

    private func canSubmitVideo(_ batch: VideoBatch) -> Bool {
        guard let destination = batch.destination else { return true }
        guard activeCount < 32 else {
            videoBatch?.message = "已有 32 个活动任务。请等任务结束或暂停部分任务，再继续加入。"
            return false
        }
        guard !savingSettings, directory == batch.directory, prepare(directory) == destination,
              saveSubtitles == batch.subtitles else {
            videoBatch?.message = "保存目录或字幕设置已变化。请恢复确认时的设置再继续，或在卡片上单独下载。"
            return false
        }
        return true
    }

    private func parseVideo(_ i: Int) {
        guard let batch = videoBatch, let list = videoList, batch.revision == list.revision else { return }
        guard canSubmitVideo(batch) else { return }
        guard resultSlots > 0 else {
            videoBatch?.message = "已保留 64 项解析结果。请先下载所需作品，释放已处理结果后继续。"
            return
        }
        videoBatch?.current = i
        videoBatch?.rows[i].canRetry = false
        videoBatch?.rows[i].status = "解析中"
        videoBatch?.message = ""
        begin(batch.rows[i].entry.url, revision: batch.revision)
    }

    func finishVideo(code: String?, cards: [ResultCard]) {
        guard let i = videoBatch?.current else { return }
        videoBatch?.current = nil
        if code == "access_expired" {
            releaseVideos()
            notice = advice("access_expired")
            return
        }
        if code == "list_capacity", resultSlots == 64 {
            videoBatch?.rows[i].status = "解析失败，单项超过 64 个结果。请指定分集。"
            videoBatch?.rows[i].canRetry = true
        } else if code == "list_capacity" {
            videoBatch?.message = "此作品的结果超过剩余容量。请释放已处理结果再试。"
            videoBatch?.rows[i].status = "容量不足"
            let retry = videoBatch?.next != i
            videoBatch?.rows[i].canRetry = retry
            return
        } else if let code {
            videoBatch?.rows[i].status = "解析失败，" + parseError(code)
            videoBatch?.rows[i].canRetry = true
        } else if let batch = videoBatch, let identity = batch.destination {
            if cards.count != 1 || cards[0].item.needsEpisode == true {
                videoBatch?.rows[i].status = "跳过，请确认分集"
            } else if !canSubmitVideo(batch) {
                videoBatch?.rows[i].status = "跳过，请在卡片上确认下载"
            } else {
                let card = cards[0]
                // Keep the single parse channel until admission is known. A
                // revoked grant must not start even one more parse.
                videoBatch?.rows[i].cardID = card.id
                videoBatch?.current = i
                parsing = true
                if submit(card, to: batch.directory, identity: identity) != nil { return }
                parsing = false
                videoBatch?.current = nil
                videoBatch?.rows[i].status = "未受理，请在卡片上确认"
            }
        } else {
            videoBatch?.rows[i].status = "已解析 \(cards.count) 项"
        }
        advanceVideo(i, code: code)
    }

    private func advanceVideo(_ i: Int, code: String?) {
        guard videoBatch?.next == i else { return }
        videoBatch?.next += 1
        if code == "site_restricted" || code == "access_denied" {
            videoBatch?.message = "已停止后续解析，请先核对访问权限。"
        } else {
            resumeVideoBatch()
        }
    }

    func submittedVideo(_ card: ResultCard, request: Int) {
        guard let i = videoBatch?.rows.firstIndex(where: { $0.cardID == card.id }) else { return }
        videoBatch?.rows[i].request = request
        videoBatch?.rows[i].canRetry = false
        videoBatch?.rows[i].status = "等待受理"
    }

    func receivedVideo(_ request: Int, task: DownloadTask, code: String? = nil) {
        guard let i = videoBatch?.rows.firstIndex(where: { $0.request == request }) else { return }
        if code == "access_expired" {
            releaseVideos()
            notice = advice("access_expired")
            return
        }
        videoBatch?.rows[i].request = nil
        if !task.canRetry { videoBatch?.rows[i].cardID = nil }
        switch task.status {
        case .accepted: videoBatch?.rows[i].status = "已加入"
        case .unknown: videoBatch?.rows[i].status = "待核对"
        default:
            videoBatch?.rows[i].status = task.message
            videoBatch?.rows[i].canRetry = task.canRetry
        }
        guard videoBatch?.current == i else { return }
        parsing = false
        videoBatch?.current = nil
        advanceVideo(i, code: code)
    }

    public func stopVideoBatch() {
        guard let i = videoBatch?.current else { return }
        videoBatch?.current = nil
        videoBatch?.message = "已停止后续加入，已提交的任务保留。"
        if videoBatch?.rows[i].request != nil {
            parsing = false
            if videoBatch?.next == i { videoBatch?.next += 1 }
            return
        }
        discardVideoParse()
        let retry = i != videoBatch?.next
        videoBatch?.rows[i].canRetry = retry
        videoBatch?.rows[i].status = "已停止"
    }

    func discardVideoBatch() {
        stopVideoBatch()
        videoBatch = nil
    }

    private var processedVideos: Set<UUID> {
        Set(tasks.lazy.filter { $0.status != .submitting && ($0.active || $0.path != nil || $0.jobID != nil) }.map(\.cardID))
    }

    public var canReleaseVideos: Bool {
        guard !parsing else { return false }
        let processed = processedVideos
        return cards.contains { processed.contains($0.id) && !$0.expired }
    }

    public func releaseProcessedVideos() {
        guard !parsing else { return }
        let processed = processedVideos
        for i in cards.indices where !cards[i].expired && processed.contains(cards[i].id) {
            _ = request("release", ["resultId": cards[i].item.resultId])
            expire(i)
        }
        cards.removeAll { processed.contains($0.id) }
    }
}
