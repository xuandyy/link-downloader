import XCTest
import LiveSession

extension WindowSessionTests {
    @MainActor
    func testPagedJobsKeepNewerRowsWithoutNotificationsOrReplay() async throws {
        let s = try await session("""
        if method == 'openLibrary':
            send(id=id, result=dict(version=1, naming='quality'))
        elif method == 'jobs':
            def job(n, version, status):
                return dict(jobId='job'+str(n), taskId='task'+str(n), title='作品'+str(n), label='1080p',
                            version=version, status=status, directory=str(pathlib.Path.cwd()),
                            directoryDevice=str(os.stat('.').st_dev), directoryInode=str(os.stat('.').st_ino),
                            basename='文件名')
            if not p:
                send(id=id, result=dict(items=[job(1, 4, 'paused')], next='page2'))
            else:
                assert p == {'cursor': 'page2'}
                send(id=id, result=dict(items=[job(1, 3, 'failed'), job(2, 2, 'unknown')]))
        else:
            raise AssertionError()
        """, persistent: true, scriptedJobs: true)
        s.onDownloadStatus = { _, _ in XCTFail("No notifications when loading jobs") }
        try await waitFor { s.hasMoreJobs }
        XCTAssertEqual(s.tasks.map(\.status), [.paused])
        s.clear()
        s.loadMoreJobs()
        try await waitFor { !s.loadingJobs }
        XCTAssertEqual(s.tasks.map(\.status), [.paused, .unknown])
        XCTAssertFalse(s.hasMoreJobs)
        XCTAssertEqual(s.activeCount, 0)
        XCTAssertFalse(s.tasks.contains { $0.canRetry })
        XCTAssertTrue(s.ready)
    }

    @MainActor
    func testSubmissionTracksOnlyAcceptedAttemptAndNewerEvents() async throws {
        let s = try await session("""
        if method == 'openLibrary':
            send(id=id, result=dict(version=1, naming='quality'))
        else:
            assert method == 'download' and p['operationId']
            send(id=id, result=dict(jobId='j', taskId='t', version=3))
            send(event='task', jobId='j', taskId='t', version=2, status='failed', code='invalid_media')
            send(event='task', jobId='j', taskId='t', version=4, status='failed', code='network_failed')
            send(event='task', jobId='j', taskId='t', version=3, status='progress', progress=0.3)
        """, persistent: true)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        let first = try XCTUnwrap(s.cards.first)
        s.download(first)
        s.download(first)
        s.clear()
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(s.tasks.count, 1)
        let task = try XCTUnwrap(s.tasks.first)
        XCTAssertEqual(task.status, .failed)
        XCTAssertTrue(task.message.contains("网络"))
        XCTAssertEqual(task.jobID, "j")
        XCTAssertTrue(s.ready)
    }
}
