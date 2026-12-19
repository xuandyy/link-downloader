import Foundation
import Combine
import MediaClient

public struct ResultCard: Identifiable {
    public let id = UUID()
    public let item: MediaItem
    public internal(set) var formatID: String
    public internal(set) var expired = false
    public internal(set) var cover: Data?
    let source: String
}

public enum DownloadStatus: String {
    case submitting, accepted, downloading, processing, cancelling
    case delivered, incomplete, failed, cancelled, unknown
}

public struct DownloadTask: Identifiable {
    public let id = UUID()
    public let cardID: UUID
    public let title: String
    public let formatID: String
    public let label: String
    public let directory: URL
    public internal(set) var status: DownloadStatus = .submitting
    public internal(set) var message = ""
    public internal(set) var progress, post, postETA, speed, eta: Double?
    public internal(set) var downloaded, total: Int64?
    public internal(set) var path, stage: String?
    public var canCancel: Bool { [.accepted, .downloading, .processing].contains(status) }
    public var active: Bool { canCancel || status == .submitting || status == .cancelling }
    var receipt: FileIdentity?
    public internal(set) var canRetry = false
}

@MainActor
public final class WindowSession: ObservableObject {
    @Published public var input = ""
    @Published public var duplicate: DownloadTask?
    @Published public internal(set) var directory: URL
    @Published public internal(set) var ready = false
    @Published public internal(set) var disconnected = false
    @Published public internal(set) var parsing = false
    @Published public internal(set) var notice = ""
    @Published public internal(set) var batchSummary = ""
    @Published public internal(set) var cards: [ResultCard] = []
    @Published public internal(set) var tasks: [DownloadTask] = []
    @Published public internal(set) var focusCard: UUID?
    public var activeCount: Int { tasks.filter(\.active).count }

    var requestIDToTask: [Int: UUID] = [:]
    var engineTasks: [String: UUID] = [:]
    var defaultFolder: URL?
    let root: URL
    public init(root: URL, directory: URL? = nil, downloadsFolder: URL? = nil) {
        self.root = root
        let url = directory ?? (downloadsFolder ?? URL.downloadsDirectory)
            .appendingPathComponent("链接解析下载器", isDirectory: true)
        defaultFolder = directory == nil ? url : nil
        self.directory = url
    }

    private var connection: EngineConnection?
    private var closing: [() -> Void] = []
    private var sequence = 100
    private var parseID: Int?
    private var source = ""
    private var inserted = 0

    public func start() {
        guard connection == nil else { return }
        disconnected = false
        notice = "正在启动媒体引擎…"
        let engine = EngineConnection()
        connection = engine
        engine.run(root: root) { [weak self] line in
            guard let self, self.connection === engine else { return }
            if let line { self.receive(line) }
            else { self.stopped() }
        }
    }

    public func shutdown(_ completion: @escaping () -> Void) {
        guard let connection else { completion(); return }
        ready = false
        closing.append(completion)
        if closing.count == 1 { connection.finish() }
    }

    private func stopped() {
        connection = nil
        ready = false
        parsing = false
        parseID = nil
        disconnected = closing.isEmpty
        if disconnected { notice = "媒体引擎已断开，请检查环境后重启引擎。" }
        let callbacks = closing
        closing.removeAll()
        callbacks.forEach { $0() }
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

    func request(_ method: String, _ params: [String: String]) -> Int? {
        let id = nextID()
        let data = try? JSONSerialization.data(withJSONObject: ["method": method, "params": params, "id": id])
        return send(data) ? id : nil
    }

    public func parse() {
        guard ready, !parsing else { return }
        source = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let id = request("parse", ["url": source]) else {
            notice = "输入过长，请只粘贴一个链接。"
            return
        }
        inserted = 0
        parseID = id
        parsing = true
        notice = "正在解析…"
    }

    public func select(_ card: ResultCard, formatID: String) {
        guard let index = cards.firstIndex(where: { $0.id == card.id }),
              !cards[index].expired, card.item.select(formatId: formatID) != nil else { return }
        cards[index].formatID = formatID
    }

    private func receive(_ data: Data) {
        guard let frame = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
        let id = frame["id"] as? Int
        if frame["event"] as? String == "task" || id.flatMap({ requestIDToTask[$0] }) != nil {
            receiveDownload(data)
        } else if id == 17, frame["event"] == nil, closing.isEmpty {
            ready = true
            notice = ""
        } else if let id, id == parseID, let event = try? JSONDecoder().decode(ParseEvent.self, from: data) {
            switch event {
            case .accepted: break
            case let .item(_, item):
                guard let first = item.formats.first else { return }
                let card = ResultCard(item: item, formatID: first.formatId, source: source)
                cards.insert(card, at: inserted)
                if inserted == 0 { focusCard = card.id }
                inserted += 1
            case let .finished(_, count, code):
                finishParsing(code: code ?? (count == 0 ? "empty" : nil))
            case let .rejected(_, code):
                finishParsing(code: code)
            }
        }
    }

    private func finishParsing(code: String?) {
        parsing = false
        parseID = nil
        switch code {
        case nil: notice = "解析完成，共 \(inserted) 项。"
        case "empty": notice = "没有可下载的格式，请换一个链接。"
        case "timeout": notice = "解析超时，请检查网络后重试。"
        case "busy": notice = "引擎忙，请稍后重试。"
        default: notice = "解析失败，请检查链接是否支持匿名访问。"
        }
    }
}
