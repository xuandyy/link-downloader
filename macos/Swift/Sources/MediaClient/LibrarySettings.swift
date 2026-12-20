import Foundation

public struct LibrarySettings: Decodable {
    public let version: Int
    public let naming: String
    public let directory: URL?
    public let identity: (device: Int32, inode: UInt64)?

    public init(from decoder: Decoder) throws {
        enum Key: CodingKey { case version, naming, directory, directoryDevice, directoryInode }
        let fields = try decoder.container(keyedBy: Key.self)
        version = try fields.decode(Int.self, forKey: .version)
        naming = try fields.decode(String.self, forKey: .naming)
        guard version > 0, ["quality", "title"].contains(naming) else { throw ClientError.invalidMessage }
        if fields.contains(.directory) || fields.contains(.directoryDevice) || fields.contains(.directoryInode) {
            let path = try fields.decode(String.self, forKey: .directory)
            guard path.hasPrefix("/"), !path.contains("\0"),
                  let device = Int32(try fields.decode(String.self, forKey: .directoryDevice)),
                  let inode = UInt64(try fields.decode(String.self, forKey: .directoryInode)) else {
                throw ClientError.invalidMessage
            }
            directory = URL(fileURLWithPath: path, isDirectory: true)
            identity = (device, inode)
        } else {
            directory = nil
            identity = nil
        }
    }
}
