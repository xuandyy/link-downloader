import Foundation

public struct DownloadBatch {
    public private(set) var accepted = 0
    public fileprivate(set) var skipped = 0
    public fileprivate(set) var rejected = 0
    fileprivate var pending = Set<Int>()
    fileprivate var reasons = Set<String>()
    private var unknown = 0

    // Cards can be cleared before the engine acknowledges all submissions.
    private var hidden = false
    mutating func hideSummary() { hidden = true }

    var summary: String {
        guard !hidden else { return "" }
        var text = "已加入 \(accepted) 项，跳过 \(skipped) 项，未受理 \(rejected) 项。"
        if !pending.isEmpty { text += "等待受理 \(pending.count) 项。" }
        if unknown > 0 { text += "\(unknown) 项未确认，请核对保存目录。" }
        return text + reasons.sorted().joined()
    }

    mutating func resolve(_ id: Int, rejection: String?) {
        guard pending.remove(id) != nil else { return }
        if let rejection {
            rejected += 1
            reasons.insert(rejection)
        } else {
            accepted += 1
        }
    }

    mutating func disconnect() {
        unknown += pending.count
        pending.removeAll()
    }
}

extension WindowSession {
    public func downloadAll() {
        guard ready, !savingSettings else { return }
        if let batch, !batch.pending.isEmpty { return }
        var result = DownloadBatch()
        lazy var identity = prepare(directory)
        for card in cards {
            if card.expired {
                result.skipped += 1
                result.reasons.insert("过期项需重新解析。")
            } else if let previous = latest(card) {
                result.skipped += 1
                if previous.active {
                    result.reasons.insert("已提交的任务不会重复加入。")
                } else if previous.path != nil {
                    result.reasons.insert("已有成品，请单独选择是否重下。")
                } else {
                    result.reasons.insert("失败、取消或结果未知的任务请单独核对。")
                }
            } else {
                if let identity, let id = submit(card, to: directory, identity: identity) {
                    result.pending.insert(id)
                } else {
                    result.rejected += 1
                    result.reasons.insert(notice)
                }
            }
        }
        batch = result
    }
}
