import Foundation
import MediaClient

signal(SIGPIPE, SIG_IGN)
do {
    let client = MediaClient(root: URL(fileURLWithPath: FileManager.default.currentDirectoryPath))
    try client.run(input: .standardInput) { line in
        try FileHandle.standardOutput.write(contentsOf: line + Data([10]))
    }
} catch {
    FileHandle.standardError.write(Data("media_session_failed\n".utf8))
    exit(1)
}
