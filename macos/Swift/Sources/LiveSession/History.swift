import Foundation

enum HistoryAction {
    case load(more: Bool), remove(String), clear
}

extension WindowSession {
    public var hasMoreHistory: Bool { historyCursor != nil }

    public func refreshHistory() {
        sendHistory("history", [:], action: .load(more: false))
    }

    public func loadMoreHistory() {
        guard let cursor = historyCursor else { return }
        sendHistory("history", ["cursor": cursor], action: .load(more: true))
    }

    public func removeHistory(_ item: DownloadTask) {
        guard history.contains(where: { $0.id == item.id }), let job = item.jobID else { return }
        sendHistory("removeHistory", ["jobId": job], action: .remove(job))
    }

    public func clearHistory() {
        sendHistory("clearHistory", [:], action: .clear)
    }

    func resetHistory() {
        cancelHistoryChecks()
        historyRequest = nil
        history = []
        historyBusy = false
        historyError = ""
        historyCursor = nil
    }

    private func cancelHistoryChecks() {
        let rows = Set(history.map(\.id))
        for key in checkingFiles.keys where rows.contains(key.task) {
            checkingFiles.removeValue(forKey: key)?.cancel()
        }
    }

    private func sendHistory(_ method: String, _ fields: [String: Any], action: HistoryAction) {
        guard library != nil, !historyBusy, let id = request(method, fields) else { return }
        cancelHistoryChecks()
        historyBusy = true
        historyRequest = (id, action)
        historyError = ""
        notice = ""
    }

    func receiveHistory(_ data: Data, error: String?) {
        guard let request = historyRequest else { return }
        historyRequest = nil
        historyBusy = false
        if let error {
            historyError = advice(error)
            return
        }
        switch request.action {
        case .clear:
            resetHistory()
            notice = "已清空历史，成品和未完成的任务已保留。"
        case .remove(let job):
            history.removeAll { $0.jobID == job }
            notice = "已移除记录，原文件已保留。"
            if history.isEmpty && hasMoreHistory { loadMoreHistory() }
        case .load(let more):
            guard let page = try? JSONDecoder().decode(JobPage.self, from: data).result else {
                historyError = "无法读取历史，请重新加载。"
                return
            }
            var rows = more ? history : []
            for item in page.items {
                guard let row = historicalTask(item) else {
                    historyError = "历史记录不完整，请重新加载。"
                    return
                }
                if !rows.contains(where: { $0.jobID == row.jobID }) { rows.append(row) }
            }
            historyCursor = page.next
            history = rows
        }
    }

    private func historicalTask(_ record: JobRecord) -> DownloadTask? {
        guard record.status == .delivered, !record.jobId.isEmpty, let directory = record.destination,
              let date = record.deliveredAt, date.isFinite, let path = record.path, path.hasPrefix("/"),
              !path.contains("\0"), URL(fileURLWithPath: path).deletingLastPathComponent().path == record.directory,
              let receipt = record.identity, let digest = record.sha256, digest.count == 32 else { return nil }
        var item = DownloadTask(cardID: UUID(), title: record.title, formatID: "", label: record.label,
                                directory: URL(fileURLWithPath: record.directory, isDirectory: true),
                                directoryIdentity: directory)
        item.deliveredAt = Date(timeIntervalSince1970: date)
        item.jobID = record.jobId
        item.version = record.version
        item.receipt = receipt
        item.sha256 = digest
        item.subtitles = record.subtitles ?? false
        item.subtitleResults = record.subtitleResults ?? []
        item.path = path
        item.status = .delivered
        if let gaps = record.missingFragments, gaps > 0 {
            item.status = .incomplete
            item.message = "内容不完整，跳过 \(gaps) 片"
            if let seconds = record.missingSeconds { item.message += "，约 \(seconds) 秒" }
            item.message += "。"
        }
        if record.code != nil { item.message += "清理异常，请核对保留材料。" }
        return item
    }
}
