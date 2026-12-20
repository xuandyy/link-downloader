import Combine
import CryptoKit
import XCTest
@testable import LiveSession

extension WindowSessionTests {
    @MainActor
    func testVerifiedProtocolSampleReachesWindow() async throws {
        let s = try await session("""
        sample = json.loads(pathlib.Path('media_protocol.json').read_text(encoding='utf-8'))['downloadVerified']
        progress, delivered = sample['events']
        # Only the request ID and destination directory are specific to this session.
        send(id=id, result=sample['reply']['result'])
        send(**progress)
        delivered['path'] = str(pathlib.Path(p['directory']) / pathlib.Path(delivered['path']).name)
        send(**delivered)
        """)
        try FileManager.default.copyItem(at: protocolSample, to: s.root.appendingPathComponent("media_protocol.json"))
        s.input = "http://127.0.0.1/clip"
        s.parse()
        try await waitFor { !s.parsing }
        var progress: DownloadTask?
        let observation = s.$tasks.sink { tasks in
            if tasks.first?.status == .downloading { progress = tasks.first }
        }
        defer { observation.cancel() }
        s.download(try XCTUnwrap(s.cards.first))
        try await waitFor { s.activeCount == 0 }
        let transfer = try XCTUnwrap(progress)
        XCTAssertEqual(transfer.stage, "downloading")
        XCTAssertEqual(transfer.progress, 0.5)
        XCTAssertEqual(transfer.downloaded, 524288)
        XCTAssertEqual(transfer.total, 1048576)
        XCTAssertEqual(transfer.speed, 262144)
        XCTAssertEqual(transfer.eta, 2)

        let task = try XCTUnwrap(s.tasks.first)
        XCTAssertEqual(task.id, transfer.id)
        XCTAssertEqual(task.status, .incomplete)
        XCTAssertEqual(task.path, s.directory.appendingPathComponent("clip.mp4").path)
        let receipt = try XCTUnwrap(task.receipt)
        XCTAssertEqual(receipt.device, 16777234)
        XCTAssertEqual(receipt.inode, 99)
        XCTAssertEqual(receipt.size, 1048576)
        XCTAssertEqual(receipt.modified, 1700000000000000000)
        XCTAssertEqual(receipt.changed, 1700000000000000000)
        XCTAssertEqual(task.sha256, Data(SHA256.hash(data: Data(count: 1048576))))
    }

    @MainActor
    func testReplacedBeforeReceiptIsNotAdopted() async throws {
        let s = try await session("""
        send(id=id, result=dict(taskId=tid))
        path = pathlib.Path(p['directory']) / 'replaced.txt'
        path.write_bytes(b'original')
        info = path.stat()
        receipt = dict(device=info.st_dev, inode=info.st_ino, size=info.st_size,
                       modified=info.st_mtime_ns, changed=info.st_ctime_ns)
        path.rename(path.with_name('saved.txt'))
        path.write_bytes(b'replaced')
        send(event='task', taskId=tid, status='delivered', path=str(path), identity=receipt)
        """)
        s.input = "http://127.0.0.1/clip"
        s.parse()
        try await waitFor { !s.parsing }
        s.download(try XCTUnwrap(s.cards.first))
        try await waitFor { s.activeCount == 0 }
        let delivered = try XCTUnwrap(s.tasks.first)
        s.open(delivered)
        XCTAssertTrue(s.notice.contains("替换"))
        XCTAssertFalse(delivered.canRetry)
    }
}
