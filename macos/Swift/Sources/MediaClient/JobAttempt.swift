import Foundation

public struct JobAttempt: Decodable {
    public let jobId, taskId: String
    public let version: Int
    public var valid: Bool { !jobId.isEmpty && !taskId.isEmpty && version > 0 }

    public struct Reply: Decodable {
        public let result: JobAttempt
    }
}
