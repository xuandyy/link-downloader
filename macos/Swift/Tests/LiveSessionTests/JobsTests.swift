import XCTest
@testable import LiveSession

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

extension WindowSessionTests {
    @MainActor
    func testLostAcknowledgmentOnlyReloadsRecordedJobOnRestart() async throws {
        let s = try await session("""
        accepted = pathlib.Path("accepted")
        if method == "openLibrary":
            send(id=id, result=dict(version=1, naming='quality'))
        elif method == "jobs":
            rows = [dict(jobId='a', taskId='b', version=2, title='作品', label='720p', status='paused',
                         directory=str(pathlib.Path.cwd()), directoryDevice='1', directoryInode='2',
                         basename='作品')] if accepted.exists() else []
            send(id=id, result=dict(items=rows))
        elif method == 'download':
            assert not accepted.exists()
            accepted.touch()
            os._exit(1)
        """, persistent: true, scriptedJobs: true)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        s.download(try XCTUnwrap(s.cards.first))
        try await waitFor { s.disconnected }
        XCTAssertEqual(s.tasks.map(\.status), [.unknown])
        s.start()
        try await waitFor { s.ready && !s.loadingJobs }
        XCTAssertEqual(s.tasks.map(\.jobID), ["a"])
        XCTAssertEqual(s.tasks.map(\.status), [.paused])
        XCTAssertTrue(s.notice.contains("历史"))
    }
}

extension WindowSessionTests {
    @MainActor
    func testUnknownJobOnlyReconcilesByVersionAndKeepsUnknownOnRejection() async throws {
        let s = try await session("""
        if method == 'openLibrary':
            send(id=id, result=dict(version=1, naming='quality'))
        elif method == 'download':
            send(id=id, result=dict(jobId='j', taskId='t', version=1))
            send(event='task', jobId='j', taskId='t', version=2, status='failed', code='unknown_outcome')
        elif method == 'reconcile':
            assert p == dict(jobId='j', version=2)
            if number == 3:
                send(id=id, error=dict(code='stale_version'))
            else:
                send(id=id, result=dict(jobId='j', taskId='check', version=3))
                send(event='task', jobId='j', taskId='check', version=4, status='delivered', path='/fixture.mp4')
        else:
            raise AssertionError()
        """, persistent: true)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        let card = try XCTUnwrap(s.cards.first)
        s.download(card)
        try await waitFor { s.tasks.first?.status == .unknown }
        let unknown = try XCTUnwrap(s.tasks.first)
        s.retry(unknown)
        s.reconcile(unknown)
        s.reconcile(unknown)
        try await waitFor { s.tasks.first?.status == .unknown && s.notice.contains("更改") }
        XCTAssertFalse(s.canDownload(card))
        s.reconcile(unknown)
        try await waitFor { s.tasks.first?.status == .delivered }
        XCTAssertEqual(s.tasks.map(\.jobID), ["j"])
        XCTAssertEqual(s.tasks.first?.attemptID, "check")
        XCTAssertTrue(s.ready)
    }
}

extension WindowSessionTests {
    @MainActor
    func testPauseWaitsForStopAndCancelStoppedJobUsesNewVersion() async throws {
        let s = try await session("""
        if method == 'openLibrary':
            send(id=id, result=dict(version=1, naming='quality'))
        elif method == 'download':
            saved = p
            send(id=id, result=dict(jobId='j', taskId='t', version=1))
            send(event='task', jobId='j', taskId='t', version=1, status='progress', stage='queued', progress=0)
        elif method == 'pause':
            assert p == dict(jobId='j', taskId='t', version=1)
            send(id=id, result=dict(accepted=True))
            send(event='task', jobId='j', taskId='t', version=2, status='paused')
        elif method == 'cancel':
            assert p['jobId'] == 'j' and p['version'] == 2
            job = dict(saved, jobId='j', taskId='t', version=3, status='cancelled', title='作品',
                       label='1080p', basename='作品')
            send(id=id, result=dict(accepted=True, job=job))
        """, persistent: true)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        let card = try XCTUnwrap(s.cards.first)
        s.download(card)
        try await waitFor { s.tasks.first?.stage == "queued" }
        let queued = try XCTUnwrap(s.tasks.first)
        XCTAssertTrue(queued.canPause)
        s.pause(queued)
        s.pause(queued)
        s.cancel(queued)
        XCTAssertEqual(s.tasks.first?.status, .pausing)
        XCTAssertEqual(s.activeCount, 1)
        try await waitFor { s.tasks.first?.status == .paused }
        XCTAssertFalse(s.canDownload(card))
        s.clear()
        let paused = try XCTUnwrap(s.tasks.first)
        XCTAssertTrue(paused.canCancel)
        XCTAssertEqual(s.activeCount, 0)
        s.cancel(paused)
        try await waitFor { s.tasks.first?.status == .cancelled }
        XCTAssertEqual(s.activeCount, 0)
        XCTAssertTrue(s.ready)
    }
}

extension WindowSessionTests {
    @MainActor
    func testRejectedPausePreservesNewerProcessingProgress() async throws {
        let s = try await session("""
        if method == 'openLibrary':
            send(id=id, result=dict(version=1, naming='quality'))
        elif method == 'download':
            send(id=id, result=dict(jobId='j', taskId='t', version=1))
            send(event='task', jobId='j', taskId='t', version=1, status='progress', stage='queued', progress=0)
        elif method == 'pause':
            send(event='task', jobId='j', taskId='t', version=1, status='progress', stage='verifying',
                 progress=1, post=.25)
            send(id=id, error=dict(code='invalid_task'))
        elif method == 'cancel':
            assert p == dict(jobId='j', taskId='t', version=1)
            send(id=id, result=dict(accepted=True))
            send(event='task', jobId='j', taskId='t', version=2, status='cancelled')
        """, persistent: true)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        s.download(try XCTUnwrap(s.cards.first))
        try await waitFor { s.tasks.first?.stage == "queued" }
        s.pause(try XCTUnwrap(s.tasks.first))
        try await waitFor { s.tasks.first?.status != .pausing }
        let processing = try XCTUnwrap(s.tasks.first)
        XCTAssertEqual(processing.status, .processing)
        XCTAssertFalse(processing.canPause)
        XCTAssertEqual(processing.post, 0.25)
        XCTAssertTrue(processing.canCancel)
        s.cancel(processing)
        try await waitFor { s.tasks.first?.status == .cancelled }
    }
}

extension WindowSessionTests {
    @MainActor
    func testRetryUsesBothReplacementLinkAndConsentAndIgnoresPreviousAttempt() async throws {
        let s = try await session("""
        if method == "openLibrary":
            send(id=id, result=dict(version=1, naming='quality'))
        elif method == 'download':
            send(id=id, result=dict(jobId='job', taskId='first', version=1))
            send(event='task', jobId='job', taskId='first', version=2, status='failed', code='network_failed')
        elif method == 'retry':
            assert p['jobId'] == 'job' and p['version'] == 2
            if not p.get('url'):
                send(id=id, error=dict(code='source_required'))
            elif not p.get('fromStart'):
                send(id=id, error=dict(code='restart_required'))
            else:
                assert p['url'] == 'replacement' and p['fromStart'] is True
                send(id=id, result=dict(jobId='job', taskId='next', version=3))
                send(event='task', jobId='job', taskId='first', version=2, status='failed', code='unknown_outcome')
                send(event='task', jobId='job', taskId='next', version=4, status='paused')
        else:
            raise AssertionError()
        """, persistent: true)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        s.download(try XCTUnwrap(s.cards.first))
        try await waitFor { s.tasks.first?.status == .failed }
        s.clear()
        let previous = try XCTUnwrap(s.tasks.first)
        s.resume(previous)
        try await waitFor { s.tasks.first?.needsSource == true }
        s.resume(try XCTUnwrap(s.tasks.first), source: "replacement")
        try await waitFor { s.tasks.first?.needsRestart == true }
        XCTAssertTrue(s.tasks.first?.needsSource == true)
        let retry = try XCTUnwrap(s.tasks.first)
        s.resume(previous)
        XCTAssertEqual(s.activeCount, 0)
        s.resume(retry, source: "replacement", fromStart: true)
        try await waitFor { s.tasks.first?.status == .paused }
        let current = try XCTUnwrap(s.tasks.first)
        XCTAssertEqual(previous.jobID, current.jobID)
        XCTAssertNotEqual(previous.id, current.id, "Old notifications must not select the new attempt")
        s.cancel(previous)
        XCTAssertEqual(s.activeCount, 0)
        XCTAssertTrue(s.ready)
    }
}

extension WindowSessionTests {
    func testSharedJobPagesDecodeAttemptAndDeliveryIdentity() throws {
        let data = try Data(contentsOf: protocolSample)
        struct Example: Decodable { let reply: JobPage }
        struct Examples: Decodable { let jobs, history: Example }
        let pages = try JSONDecoder().decode(Examples.self, from: data)
        let stopped = try XCTUnwrap(pages.jobs.reply.result.items.first)
        let done = try XCTUnwrap(pages.history.reply.result.items.first)
        XCTAssertEqual(stopped.status, .paused)
        XCTAssertEqual(stopped.version, 2)
        XCTAssertEqual(done.version, 4)
        XCTAssertEqual(stopped.jobId, done.jobId)
        XCTAssertNotEqual(stopped.taskId, done.taskId)
        XCTAssertEqual(done.status, .delivered)
        XCTAssertEqual(done.identity?.size, 1_048_576)
        XCTAssertEqual(done.sha256?.count, 32)
        XCTAssertEqual(done.deliveredAt, 1700000001.5)
    }
}

extension WindowSessionTests {
    @MainActor
    func testDuplicateAdmissionRefreshesRecordsWithoutBlindRetry() async throws {
        let s = try await session("""
        if method == 'openLibrary':
            send(id=id, result=dict(version=1, naming='quality'))
        elif method == 'jobs':
            if pathlib.Path('duplicate').exists():
                row = dict(jobId='job', taskId='attempt', title='作品', label='MP4', version=2,
                           status='paused', directory=str(pathlib.Path.cwd()), directoryDevice='1',
                           directoryInode='2', basename='作品')
                send(id=id, result=dict(items=[row]))
            else:
                send(id=id, result=dict(items=[]))
        elif method == 'download':
            pathlib.Path('duplicate').touch(exist_ok=False)
            send(id=id, error=dict(code='stale_version'))
        """, persistent: true, scriptedJobs: true)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        let card = try XCTUnwrap(s.cards.first)
        s.download(card)
        try await waitFor { s.activeCount == 0 && !s.loadingJobs }
        XCTAssertFalse(s.tasks.contains { $0.canRetry })
        XCTAssertFalse(s.canDownload(card))
        XCTAssertEqual(s.tasks.last?.jobID, "job")
        XCTAssertTrue(s.notice.contains("历史"))
        XCTAssertTrue(s.ready)
    }
}
