import XCTest
@testable import LiveSession

extension WindowSessionTests {
    func testDeliveryDirectoryOnlyIgnoresRepeatedSeparators() {
        XCTAssertTrue(DirectoryIdentity.isDirectChild("/work/a/file", of: "/work//a"))
        XCTAssertTrue(DirectoryIdentity.isDirectChild("/work/a/\u{301}x", of: "/work/a"))
        XCTAssertFalse(DirectoryIdentity.isDirectChild("/work/a/\u{301}x", of: "/work"))
        for path in ["/work/ab/file", "/work/a/b/file", "/work/a/../file", "/work/a/.", "work/a/file"] {
            XCTAssertFalse(DirectoryIdentity.isDirectChild(path, of: "/work/a"))
        }
    }

    @MainActor
    func testHistoryLoadsOnlyOnRequestAndRemovalKeepsFiles() async throws {
        let s = try await session("""
        if method == 'openLibrary':
            send(id=id, result=dict(version=1, naming='quality'))
        elif method == 'history':
            path = pathlib.Path.cwd() / ('older.mp4' if p else 'newest.mp4')
            path.write_bytes(b'video')
            st = path.stat()
            identity = dict(device=st.st_dev, inode=st.st_ino, size=st.st_size, modified=st.st_mtime_ns,
                            changed=st.st_ctime_ns)
            item = dict(jobId=path.stem, taskId=tid, version=2, title='作品', label='高清', status='delivered',
                        basename=path.stem, directory=str(path.parent).replace('/', '//', 2) if p else str(path.parent),
                        directoryDevice=str(st.st_dev),
                        directoryInode=str(path.parent.stat().st_ino), path=str(path), identity=identity,
                        sha256='DKsclhdAT68rJOIh4YnKWUWBPhTT92Y0WwnKE7vij/w=', deliveredAt=1700000000,
                        missingFragments=2, missingSeconds=1.5, code='ownership_changed')
            send(id=id, result=dict(items=[item], next=None if p else '2'))
        elif method == 'removeHistory':
            assert p == {'jobId':'newest'}
            send(id=id, result=True)
        elif method == 'clearHistory':
            assert p == {}
            send(id=id, result=True)
        """, persistent: true)
        XCTAssertTrue(s.history.isEmpty)
        s.refreshHistory()
        try await waitFor { !s.historyBusy }
        XCTAssertEqual(s.history.map(\.status), [.incomplete])
        let first = try XCTUnwrap(s.history.first)
        XCTAssertTrue(first.message.contains("1.5"))
        XCTAssertTrue(first.message.contains("成品已交付，清理异常"))
        XCTAssertTrue(s.hasMoreHistory)
        s.loadMoreHistory()
        try await waitFor { !s.historyBusy }
        XCTAssertEqual(s.history.map(\.jobID), ["newest", "older"])
        s.presentFile = { _, _ in XCTFail("Removed or changed file cannot be shown"); return true }
        s.open(first)
        s.removeHistory(first)
        try await waitFor { !s.historyBusy }
        XCTAssertEqual(s.history.map(\.jobID), ["older"])
        s.clearHistory()
        try await waitFor { !s.historyBusy }
        XCTAssertTrue(s.history.isEmpty)
        XCTAssertTrue(FileManager.default.fileExists(atPath: try XCTUnwrap(first.path)))
    }
}
