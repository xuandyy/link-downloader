enum DemoFormat: String, CaseIterable, Hashable {
    case fullHD = "1080p · H.264"
    case hd = "720p · H.264"
    case audio = "仅音频 · M4A"
}

enum DemoOutcome: String, CaseIterable, Hashable {
    case complete = "完整完成"
    case failed = "失败"
    case partial = "有限缺片"
    case repaired = "缺片已补齐"
    case unknown = "结果未知"
}

enum DemoPhase: Equatable {
    case ready
    case downloading(Int)
    case processing(Int)
    case cancelling
    case cancelled
    case finished(DemoOutcome)

    var isActive: Bool {
        switch self {
        case .downloading, .processing, .cancelling: return true
        case .ready, .cancelled, .finished: return false
        }
    }
}

struct DemoItem: Identifiable {
    let id: Int
    fileprivate(set) var format: DemoFormat?
    fileprivate(set) var phase = DemoPhase.ready
    fileprivate var result = DemoOutcome.complete
    private var stopCountdown = 0

    fileprivate init(id: Int) {
        self.id = id
    }

    var canStart: Bool { phase == .ready && format != nil }

    fileprivate mutating func cancel() {
        guard phase.isActive, phase != .cancelling else { return }
        phase = .cancelling
        // 计时器由两项共用。即使下一拍马上到来，也要保留至少 1.5 秒的取消提示。
        stopCountdown = 4
    }

    fileprivate mutating func advance() {
        switch phase {
        case .downloading(let progress):
            let increment = id == 0 ? 5 : 4
            phase = progress == 100 ? .processing(0) : .downloading(progress + increment)
        case .processing(let progress):
            phase = progress == 100 ? .finished(result) : .processing(progress + 20)
        case .cancelling:
            stopCountdown -= 1
            if stopCountdown == 0 { phase = .cancelled }
        case .ready, .cancelled, .finished:
            break
        }
    }
}

struct Demo {
    private(set) var items: [DemoItem] = []
    var outcome = DemoOutcome.complete

    var hasActive: Bool { items.contains { $0.phase.isActive } }
    var canStart: Bool { !items.isEmpty && items.allSatisfy(\.canStart) }

    mutating func parse(pair: Bool) {
        // 固定样例按编号排列，卡片编号就是下标。
        items = pair ? [DemoItem(id: 0), DemoItem(id: 1)] : [DemoItem(id: 0)]
    }

    mutating func choose(_ format: DemoFormat?, for id: Int) {
        guard items.indices.contains(id), items[id].phase == .ready else { return }
        items[id].format = format
    }

    mutating func start() {
        guard canStart else { return }
        for index in items.indices {
            start(index)
        }
    }

    mutating func start(_ id: Int) {
        guard items.indices.contains(id), items[id].canStart else { return }
        items[id].result = outcome
        items[id].phase = .downloading(0)
    }

    mutating func tick() {
        for index in items.indices {
            items[index].advance()
        }
    }

    mutating func cancel(_ id: Int) {
        guard items.indices.contains(id) else { return }
        items[id].cancel()
    }

    mutating func retry(_ id: Int) {
        guard items.indices.contains(id), items[id].phase == .finished(.failed) else { return }
        items[id].result = .complete
        items[id].phase = .downloading(0)
    }

    mutating func disconnect() {
        for index in items.indices where items[index].phase.isActive {
            items[index].phase = .finished(.unknown)
        }
    }
}
