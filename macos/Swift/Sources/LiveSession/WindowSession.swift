import Foundation
import Combine
import ImageIO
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
    private var resolveID: Int?
    private var discarded = false
    private var covers: [Int: UUID] = [:]
    private var retained: [UUID] = []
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
        resolveID = nil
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
        guard let id = request("resolve", ["text": input]) else {
            notice = "输入过长，请只粘贴一个链接。"
            return
        }
        resolveID = id
        discarded = false
        parsing = true
        notice = "正在解析…"
    }

    public func reparse(_ card: ResultCard) {
        guard ready, !parsing, cards.contains(where: { $0.id == card.id && $0.expired }) else { return }
        discarded = false
        begin(card.source)
    }

    private func begin(_ url: String) {
        source = url
        inserted = 0
        parsing = true
        notice = "正在解析…"
        parseID = request("parse", ["url": url])
        if parseID == nil { finishParsing(code: "invalid_request") }
    }

    public func clear() {
        for card in cards where !card.expired { _ = request("release", ["resultId": card.item.resultId]) }
        discarded = parsing
        retained.removeAll()
        covers.removeAll()
        cards.removeAll()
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
        if let card = cards.first(where: { !$0.expired && $0.source == url }) {
            notice = "已有解析结果，已定位到原卡片。"
            focusCard = card.id
            return
        }
        begin(url)
    }

    public func select(_ card: ResultCard, formatID: String) {
        guard let index = cards.firstIndex(where: { $0.id == card.id }),
              !cards[index].expired, card.item.select(formatId: formatID) != nil else { return }
        cards[index].formatID = formatID
    }

    private func receive(_ data: Data) {
        guard let frame = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
        let id = frame["id"] as? Int
        if let id, let card = covers[id] {
            if frame["event"] as? String == "cover" || frame["error"] != nil {
                covers[id] = nil
                guard let i = cards.firstIndex(where: { $0.id == card && !$0.expired }),
                      frame["resultId"] as? String == cards[i].item.resultId,
                      let payload = frame["data"] as? String, let bytes = Data(base64Encoded: payload),
                      bytes.count <= 512 * 1024 else { return }
                loadCover(bytes, for: card)
            }
        } else if frame["event"] as? String == "task" || id.flatMap({ requestIDToTask[$0] }) != nil {
            receiveDownload(data)
        } else if let id, id == resolveID {
            resolved(frame)
        } else if id == 17, frame["event"] == nil, closing.isEmpty {
            ready = true
            notice = ""
        } else if let id, id == parseID, let event = try? JSONDecoder().decode(ParseEvent.self, from: data) {
            switch event {
            case .accepted: break
            case let .item(_, item):
                guard !discarded, let first = item.formats.first else {
                    _ = request("release", ["resultId": item.resultId])
                    return
                }
                let card = ResultCard(item: item, formatID: first.formatId, source: source)
                // The engine evicts the oldest result when its 64 slots are full.
                if retained.count == 64 {
                    let old = retained.removeFirst()
                    if let i = cards.firstIndex(where: { $0.id == old }) {
                        cards[i].expired = true
                        cards[i].cover = nil
                    }
                }
                retained.append(card.id)
                cards.insert(card, at: inserted)
                if item.hasCover == true, let id = request("cover", ["resultId": item.resultId]) {
                    covers[id] = card.id
                }
                if inserted == 0 { focusCard = card.id }
                inserted += 1
            case let .finished(_, count, code):
                finishParsing(code: code ?? (count == 0 ? "empty" : nil))
            case let .rejected(_, code):
                finishParsing(code: code)
            }
        }
    }

    private let images = DispatchQueue(label: "LiveSession.covers", qos: .utility)

    private func loadCover(_ bytes: Data, for card: UUID) {
        images.async { [weak self] in
            let options: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                             kCGImageSourceThumbnailMaxPixelSize: 400,
                                             kCGImageSourceCreateThumbnailWithTransform: true]
            let jpeg = NSMutableData()
            guard let source = CGImageSourceCreateWithData(bytes as CFData, nil),
                  let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary),
                  let output = CGImageDestinationCreateWithData(jpeg, "public.jpeg" as CFString, 1, nil) else { return }
            CGImageDestinationAddImage(output, image, nil)
            guard CGImageDestinationFinalize(output) else { return }
            let thumbnail = jpeg as Data
            DispatchQueue.main.async { [weak self] in
                guard let self, let i = self.cards.firstIndex(where: { $0.id == card && !$0.expired }) else { return }
                self.cards[i].cover = thumbnail
            }
        }
    }

    private func finishParsing(code: String?) {
        parsing = false
        parseID = nil
        guard !discarded else { return }
        switch code {
        case nil: notice = "解析完成，共 \(inserted) 项。"
        case "no_link": notice = "未找到链接，请粘贴一个网址或单独的 BV 号。"
        case "unsupported_url": notice = "不支持此类型，请使用 HTTP 或 HTTPS 网址。"
        case "multiple_links": notice = "发现多个链接，请一次只提交一个。"
        case "empty", "empty_result": notice = "没有可下载的格式，请换一个链接。"
        case "timeout": notice = "解析超时，请检查网络后重试。"
        case "busy": notice = "引擎忙，请稍后重试。"
        default: notice = "解析失败，请检查链接是否支持匿名访问。"
        }
    }
}
