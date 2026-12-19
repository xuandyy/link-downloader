import Foundation
import MediaClient

private func writeLine(_ line: Data) throws {
    let deadline = ContinuousClock.now + .seconds(3)
    var data = line + Data([10])
    var target = pollfd(fd: STDOUT_FILENO, events: Int16(POLLOUT), revents: 0)
    while !data.isEmpty {
        guard ContinuousClock.now < deadline else { throw ClientError.disconnected }
        let ready = poll(&target, 1, 100)
        if ready == 0 || (ready < 0 && errno == EINTR) { continue }
        guard ready > 0 else { throw ClientError.disconnected }
        let count = data.withUnsafeBytes { Darwin.write(target.fd, $0.baseAddress, $0.count) }
        if count > 0 {
            data.removeFirst(count)
        } else if errno != EAGAIN && errno != EINTR {
            throw ClientError.disconnected
        }
    }
}

signal(SIGPIPE, SIG_IGN)
do {
    let flags = fcntl(STDOUT_FILENO, F_GETFL)
    guard flags >= 0, fcntl(STDOUT_FILENO, F_SETFL, flags | O_NONBLOCK) == 0 else {
        throw ClientError.disconnected
    }
    defer { _ = fcntl(STDOUT_FILENO, F_SETFL, flags) }
    let client = MediaClient(root: URL(fileURLWithPath: FileManager.default.currentDirectoryPath))
    try client.run(input: .standardInput, emit: writeLine)
} catch {
    let errorLine = #"{"error":{"code":"disconnected","outcome":"unknown_outcome"}}"#
    try? FileHandle.standardError.write(contentsOf: Data((errorLine + "\n").utf8))
    exit(1)
}
