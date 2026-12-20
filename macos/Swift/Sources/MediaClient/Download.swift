import Foundation

extension MediaSelection {
    public func downloadRequest(id: Int, directory: URL,
                                expectedDirectory: (device: Int32, inode: UInt64)? = nil,
                                basename: String? = nil, operationID: String? = nil,
                                subtitles: Bool = false) throws -> Data {
        guard directory.isFileURL else { throw ClientError.invalidMessage }
        var params: [String: Any] = ["resultId": resultId, "formatId": formatId, "directory": directory.path]
        if subtitles { params["subtitles"] = true }
        params["basename"] = basename
        params["operationId"] = operationID
        if let expectedDirectory {
            params["directoryDevice"] = String(expectedDirectory.device)
            params["directoryInode"] = String(expectedDirectory.inode)
        }
        return try JSONSerialization.data(withJSONObject: ["id": id, "method": "download", "params": params])
    }
}

public enum DownloadEvent: Decodable {
    case accepted(id: Int, taskId: String)
    case rejected(id: Int, code: String)
    case missingTool(id: Int, tool: String)
    case progress(taskId: String, progress: Double, post: Double?, postETA: Double?)
    case delivered(taskId: String, path: String)
    case deliveredWithGaps(taskId: String, path: String, missingFragments: Int, missingSeconds: Double?)
    case failed(taskId: String, code: String?)
    case paused(taskId: String)
    case cancelled(taskId: String, code: String?)

    public init(from decoder: Decoder) throws {
        enum Key: String, CodingKey {
            case id, result, error, code, tool, taskId, event, status, progress, post, path
            case missingFragments, missingSeconds
            case postETA = "post_eta"
        }
        let fields = try decoder.container(keyedBy: Key.self)
        if !fields.contains(.event) {
            let id = try fields.decode(Int.self, forKey: .id)
            if fields.contains(.error) {
                let error = try fields.nestedContainer(keyedBy: Key.self, forKey: .error)
                let code = try error.decode(String.self, forKey: .code)
                if code == "missing_tool", let tool = try error.decodeIfPresent(String.self, forKey: .tool) {
                    self = .missingTool(id: id, tool: tool)
                } else {
                    self = .rejected(id: id, code: code)
                }
            } else {
                let result = try fields.nestedContainer(keyedBy: Key.self, forKey: .result)
                self = .accepted(id: id, taskId: try result.decode(String.self, forKey: .taskId))
            }
            return
        }
        guard try fields.decode(String.self, forKey: .event) == "task" else { throw ClientError.invalidMessage }
        let task = try fields.decode(String.self, forKey: .taskId)
        switch try fields.decode(String.self, forKey: .status) {
        case "progress":
            self = .progress(taskId: task, progress: try fields.decode(Double.self, forKey: .progress),
                             post: try fields.decodeIfPresent(Double.self, forKey: .post),
                             postETA: try fields.decodeIfPresent(Double.self, forKey: .postETA))
        case "delivered":
            let path = try fields.decode(String.self, forKey: .path)
            guard !path.isEmpty else { throw ClientError.invalidMessage }
            if fields.contains(.missingFragments) || fields.contains(.missingSeconds) {
                let count = try fields.decode(Int.self, forKey: .missingFragments)
                let seconds = try fields.decodeIfPresent(Double.self, forKey: .missingSeconds)
                guard count > 0, seconds.map({ $0 > 0 && $0.isFinite }) ?? true else {
                    throw ClientError.invalidMessage
                }
                self = .deliveredWithGaps(taskId: task, path: path, missingFragments: count, missingSeconds: seconds)
            } else {
                self = .delivered(taskId: task, path: path)
            }
        case "failed":
            self = .failed(taskId: task, code: try fields.decodeIfPresent(String.self, forKey: .code))
        case "paused": self = .paused(taskId: task)
        case "cancelled":
            self = .cancelled(taskId: task, code: try fields.decodeIfPresent(String.self, forKey: .code))
        default:
            throw ClientError.invalidMessage
        }
    }
}
