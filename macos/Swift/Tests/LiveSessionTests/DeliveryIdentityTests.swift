import XCTest
import LiveSession

extension WindowSessionTests {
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
