import Foundation
import MediaClient

// One input pipe per run. Never wait for the engine or a full pipe on the UI thread.
final class EngineConnection {
    private let pipe = Pipe()
    let channel = PrivateChannel()
    private let writes = DispatchQueue(label: "LiveSession.commands")

    func run(root: URL, library: URL?, allowLoopbackSamples: Bool, receive: @escaping @MainActor (Data?) -> Void) {
        _ = fcntl(pipe.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
        DispatchQueue.global(qos: .userInitiated).async { [pipe, channel] in
            let input = pipe.fileHandleForReading
            do {
                let client = MediaClient(root: root, library: library, allowLoopbackSamples: allowLoopbackSamples)
                try client.run(input: input, channel: library == nil ? nil : channel) { line in
                    DispatchQueue.main.sync { receive(line) }
                }
            } catch {
                // MediaClient already terminates the process group on abnormal exit.
                // Only confirmed replies, never raw diagnostics, reach the window.
            }
            try? input.close()
            DispatchQueue.main.async { receive(nil) }
        }
    }

    func write(_ data: Data) {
        writes.async { [writer = pipe.fileHandleForWriting] in
            do { try writer.write(contentsOf: data + [10]) }
            catch { try? writer.close() }
        }
    }

    func finish() {
        writes.async { [writer = pipe.fileHandleForWriting] in try? writer.close() }
    }
}
