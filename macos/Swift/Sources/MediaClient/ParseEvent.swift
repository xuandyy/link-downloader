import Foundation

public struct MediaSelection: Encodable {
    public let resultId: String
    public let formatId: String
}

public struct MediaItem: Decodable {
    public struct Format: Decodable {
        public let formatId: String
        public let label: String
        public let kind: String?
        public let basenameQuality, basenameTitle, `extension`: String?
        public let codec: String?
        public let bitrate: Double?
        public let size: Int64?
    }

    public let resultId: String
    public let title: String
    public let platform: String?
    public let author: String?
    public let duration: Double?
    public let hasCover: Bool?
    public let needsEpisode: Bool?
    public let formats: [Format]

    public func select(formatId: String) -> MediaSelection? {
        guard formats.contains(where: { $0.formatId == formatId }) else { return nil }
        return MediaSelection(resultId: resultId, formatId: formatId)
    }
}

public enum ParseEvent: Decodable {
    case accepted(id: Int)
    case item(id: Int, MediaItem)
    case finished(id: Int, count: Int, code: String?)
    case rejected(id: Int, code: String)

    public init(from decoder: Decoder) throws {
        struct Header: Decodable {
            struct Result: Decodable { let accepted: Bool }
            struct Failure: Decodable { let code: String }
            let id: Int
            let result: Result?
            let error: Failure?
            let event: String?
            let count: Int?
            let code: String?
        }
        let header = try Header(from: decoder)
        switch header.event {
        case "item":
            self = .item(id: header.id, try MediaItem(from: decoder))
        case "parse_end":
            guard let count = header.count, count >= 0 else { throw ClientError.invalidMessage }
            self = .finished(id: header.id, count: count, code: header.code)
        case nil:
            if let error = header.error {
                self = .rejected(id: header.id, code: error.code)
            } else if header.result?.accepted == true {
                self = .accepted(id: header.id)
            } else {
                throw ClientError.invalidMessage
            }
        default:
            throw ClientError.invalidMessage
        }
    }
}
