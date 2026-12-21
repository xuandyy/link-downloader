import Foundation

public struct VideoBatch {
    public struct Row: Identifiable {
        public let id = UUID()
        public let entry: VideoEntry
        public fileprivate(set) var status = "待解析"
        public fileprivate(set) var canRetry = false
    }

    public fileprivate(set) var rows: [Row]
    public let download: Bool
    public fileprivate(set) var message = ""
    public var running: Bool { current != nil }
    public var canResume: Bool { !running && next < rows.count }
    fileprivate let revision: UUID?
    fileprivate var next = 0
    fileprivate var current: Int?
}

extension WindowSession {
    private var parsedVideoURLs: Set<String> {
        Set(cards.lazy.filter { !$0.expired && $0.parseCompleted }.map(\.source))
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
        let joined = joinedVideoURLs
        let rows = list.orderedSelection.compactMap { joined.contains($0.url) ? nil : VideoBatch.Row(entry: $0) }
        guard !rows.isEmpty else { return }
        closeVideos()
        videoList?.selected = []
        videoBatch = VideoBatch(rows: rows, download: download, revision: list.revision)
        resumeVideoBatch()
    }

    public func resumeVideoBatch() {
        guard ready, !parsing, let batch = videoBatch, batch.canResume else { return }
        let parsed = parsedVideoURLs
        for i in batch.next..<batch.rows.count {
            if parsed.contains(batch.rows[i].entry.url) {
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
              let i = batch.rows.firstIndex(where: { $0.id == row.id }), batch.rows[i].canRetry,
              !parsedVideoURLs.contains(row.entry.url) else { return }
        parseVideo(i)
    }

    private func parseVideo(_ i: Int) {
        guard let batch = videoBatch, let list = videoList, batch.revision == list.revision else { return }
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
        } else {
            videoBatch?.rows[i].status = "已解析 \(cards.count) 项"
        }
        guard videoBatch?.next == i else { return }
        videoBatch?.next += 1
        if code == "site_restricted" || code == "access_denied" {
            videoBatch?.message = "已停止后续解析，请先核对访问权限。"
        } else {
            resumeVideoBatch()
        }
    }

    public func stopVideoBatch() {
        guard let i = videoBatch?.current else { return }
        discardVideoParse()
        let retry = i != videoBatch?.next
        videoBatch?.rows[i].canRetry = retry
        videoBatch?.rows[i].status = "已停止"
        videoBatch?.current = nil
        videoBatch?.message = "已停止后续加入，已提交的任务保留。"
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
