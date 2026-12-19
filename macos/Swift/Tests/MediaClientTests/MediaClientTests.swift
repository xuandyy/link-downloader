import XCTest
import MediaClient

final class MediaClientTests: XCTestCase {
    let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent()

    func testRealHandshake() throws {
        let samples = try JSONSerialization.jsonObject(
            with: Data(contentsOf: root.appendingPathComponent("macos/media_protocol.json"))
        ) as! [String: [String: NSDictionary]]
        var replies = [NSDictionary]()
        let pipe = Pipe()
        try pipe.fileHandleForWriting.close()
        try MediaClient(root: root).run(input: pipe.fileHandleForReading) { line in
            replies.append(try JSONSerialization.jsonObject(with: line) as! NSDictionary)
        }
        XCTAssertEqual(replies.count, 2)
        guard replies.count == 2 else { return }
        XCTAssertEqual(replies[0], samples["hello"]?["reply"])
        XCTAssertEqual(replies[1], samples["shutdown"]?["reply"])
    }
}

extension MediaClientTests {
    func testFragmentAndMultipleLines() throws {
        var reader = MessageReader()
        let first = Data("{\"title\":\"视频\"}".utf8)
        XCTAssertTrue(try reader.append(first.prefix(11)).isEmpty)
        let rest = first.dropFirst(11) + Data("\n{}\n".utf8)
        XCTAssertEqual(try reader.append(rest), [first, Data("{}".utf8)])
    }

    func testExplicitShutdown() throws {
        let pipe = Pipe()
        try pipe.fileHandleForWriting.write(contentsOf: Data("{\"id\":72,\"method\":\"shutdown\"}\n".utf8))
        var ids = [Int]()
        try MediaClient(root: root).run(input: pipe.fileHandleForReading) { line in
            let message = try JSONSerialization.jsonObject(with: line) as! NSDictionary
            ids.append(message["id"] as! Int)
        }
        XCTAssertEqual(ids, [17, 72])
    }
}
