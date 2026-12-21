import XCTest
import LiveSession

final class WindowSessionTests: XCTestCase {
    private let root = (0..<5).reduce(URL(fileURLWithPath: #filePath)) { url, _ in url.deletingLastPathComponent() }
    var protocolSample: URL { root.appendingPathComponent("macos/tests/media_protocol.json") }

    // Exercise the same MediaClient, pipes and observable state as the window.
    // Only the remote end is scripted to reproduce event order and faults.
    @MainActor
    func session(_ commands: String = "", persistent: Bool = false,
                 startupFailure: Bool = false, capability: Bool = true, scriptedJobs: Bool = false,
                 parseCommands: String = "") async throws -> WindowSession {
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try fm.createDirectory(at: folder.appendingPathComponent("macos/engine"), withIntermediateDirectories: true)
        addTeardownBlock { try fm.removeItem(at: folder) }
        try fm.createSymbolicLink(at: folder.appendingPathComponent(".venv-macos"),
                                  withDestinationURL: root.appendingPathComponent(".venv-macos"))
        let script = """
        import sys, json, pathlib, os
        def send(**data):
            print(json.dumps(data), flush=True)
        number = 0
        active = set()
        for line in sys.stdin:
            req = json.loads(line)
            id, method, p = req['id'], req['method'], req['params']
            if method == 'hello':
                send(id=id, result=dict(major=1, capabilities=['jobsV1'] if \(capability && persistent ? "True" : "False") else [],
                                     credentials=False))
            elif method == 'jobs' and \(scriptedJobs ? "False" : "True"):
                send(id=id, result=dict(items=[]))
            elif method == 'shutdown':
                for task in active:
                    send(event='task', taskId=task, status='failed', code='interrupted')
                send(id=id, result=True)
                break
            elif method == 'resolve':
                send(id=id, result=dict(url=p['text'].strip()))
            elif method in ('release', 'stopList'):
                send(id=id, result=True)
            elif method == 'cover':
                send(id=id, result=dict(accepted=True))
                send(id=id, event='cover', resultId=p['resultId'],
                     data='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')
            elif method == 'parse':
                send(id=id, result=dict(accepted=True))
                \(parseCommands.replacingOccurrences(of: "\n", with: "\n        "))
                if p['url'].endswith('/slow') and not pathlib.Path('partial').exists():
                    pathlib.Path('partial').touch()
                    send(id=id, event='item', title='partial', resultId='partial',
                         formats=[dict(formatId='v', label='v')])
                    send(id=id, event='parse_end', count=1, code='timeout')
                    continue
                for k in range(2):
                    send(id=id, event='item', title=p['url'].split('/')[-1] + str(k),
                         resultId=f'r{id}-{k}', hasCover=k == 1, formats=[dict(formatId=f, label=f,
                             basenameQuality='Demo ['+f+']', basenameTitle='Demo', extension='mp4' if f=='v' else '')
                             for f in ('v', 'a')])
                send(id=id, event='parse_end', count=2)
            else:
                number += 1
                tid = str(number)
                \(commands.replacingOccurrences(of: "\n", with: "\n        "))
        """
        try script.write(to: folder.appendingPathComponent("macos/engine/media_engine.py"), atomically: true, encoding: .utf8)
        let session = WindowSession(root: folder, downloadsFolder: folder,
                                    library: persistent ? folder.appendingPathComponent("library") : nil,
                                    allowLoopbackSamples: persistent)
        addTeardownBlock {
            await withCheckedContinuation { continuation in
                Task { @MainActor in session.shutdown { continuation.resume() } }
            }
        }
        session.start()
        try await waitFor { startupFailure ? session.disconnected : session.ready }
        return session
    }

    @MainActor
    func waitFor(file: StaticString = #filePath, line: UInt = #line, _ done: () -> Bool) async throws {
        let end = ContinuousClock.now + .seconds(3)
        while !done() {
            if ContinuousClock.now >= end {
                XCTFail("Window did not reach expected state", file: file, line: line)
                throw CancellationError()
            }
            try await Task.sleep(for: .milliseconds(10))
        }
    }

    @MainActor
    func testParseAndSelect() async throws {
        let s = try await session()
        s.input = "http://127.0.0.1/A"
        s.parse()
        XCTAssertTrue(s.parsing)
        s.input = "http://127.0.0.1/B"
        s.parse()
        try await waitFor { !s.parsing }
        XCTAssertEqual(s.cards.map(\.item.title), ["A0", "A1"])
        XCTAssertEqual(s.cards.map(\.formatID), ["v", "v"])
        XCTAssertTrue(s.input.hasSuffix("B"))
        s.select(try XCTUnwrap(s.cards.first), formatID: "a")
        XCTAssertEqual(s.cards.map(\.formatID), ["a", "v"])
    }
}

extension WindowSessionTests {
    @MainActor
    func testSubmitAndOpenReceipt() async throws {
        let s = try await session("""
        send(id=id, result=dict(taskId=tid))
        path = pathlib.Path(p['directory']) / ('copy ' + p['formatId'] + '.mp4')
        path.write_bytes(b'test')
        send(event='task', taskId=tid, status='delivered', path=str(path))
        """)
        XCTAssertFalse(FileManager.default.fileExists(atPath: s.directory.path))
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        s.select(try XCTUnwrap(s.cards.first), formatID: "a")
        s.download(s.cards[0])
        XCTAssertEqual(s.activeCount, 1)
        try await waitFor { s.activeCount == 0 }
        let task = try XCTUnwrap(s.tasks.first)
        XCTAssertEqual(task.status, .delivered)
        XCTAssertEqual(task.path, s.directory.appendingPathComponent("copy a.mp4").path)
        let path = try XCTUnwrap(task.path)
        try FileManager.default.removeItem(atPath: path)
        let before = s.notice
        s.open(task)
        XCTAssertNotEqual(s.notice, before)
    }
}

extension WindowSessionTests {
    @MainActor
    func testDuplicateFocusAndClear() async throws {
        let s = try await session()
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        let first = try XCTUnwrap(s.cards.first)
        s.select(first, formatID: "a")
        s.input = "http://127.0.0.1/B"
        s.parse()
        try await waitFor { !s.parsing }
        s.input = " http://127.0.0.1/A "
        s.parse()
        try await waitFor { !s.parsing }
        XCTAssertEqual(s.focusCard, first.id)
        XCTAssertEqual(s.cards.map(\.item.title), ["B0", "B1", "A0", "A1"])
        XCTAssertEqual(s.cards.first(where: { $0.id == first.id })?.formatID, "a")
        s.input = "http://127.0.0.1/C"
        s.parse()
        s.clear()
        try await waitFor { !s.parsing }
        XCTAssertTrue(s.cards.isEmpty)
        XCTAssertFalse(s.canDownload(first))
    }
}

extension WindowSessionTests {
    @MainActor
    func testCoverMatchesOnlyItsCard() async throws {
        let s = try await session()
        s.input = "http://127.0.0.1/C"
        s.parse()
        try await waitFor { s.cards.last?.cover != nil && !s.parsing }
        XCTAssertNil(s.cards.first?.cover)
        XCTAssertEqual(s.cards.last?.item.title, "C1")
        let data = try Data(contentsOf: protocolSample)
        let samples = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: [String: Any]])
        let events = try XCTUnwrap(samples["cover"]?["events"] as? [[String: Any]])
        let encoded = try XCTUnwrap(events.first?["data"] as? String)
        XCTAssertEqual(s.cards.last?.cover, try XCTUnwrap(Data(base64Encoded: encoded)))
    }
}

extension WindowSessionTests {
    @MainActor
    func testWaitForDeliveryAndKeepGapWarning() async throws {
        let s = try await session("""
        send(id=id, result=dict(taskId=tid))
        if number == 1:
            send(event='task', taskId=tid, status='progress', progress=1, stage='verifying',
                 downloaded=1234, total=1234)
        else:
            send(event='task', taskId='1', status='delivered', path='/sample.mp4',
                 missingFragments=3, missingSeconds=4.5, code='ownership_changed')
            send(event='task', taskId=tid, status='failed', code='merge_failed')
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        s.download(try XCTUnwrap(s.cards.first))
        try await waitFor { s.tasks.first?.status == .processing }
        XCTAssertEqual(s.tasks.first?.stage, "verifying")
        XCTAssertEqual(s.tasks.first?.downloaded, 1234)
        XCTAssertNil(s.tasks.first?.path)
        s.download(try XCTUnwrap(s.cards.last))
        try await waitFor { s.activeCount == 0 }
        let result = try XCTUnwrap(s.tasks.last)
        XCTAssertEqual(result.status, .incomplete)
        XCTAssertTrue(result.message.contains("3"))
        XCTAssertTrue(result.message.contains("4.5"))
        XCTAssertFalse(result.canRetry)
        XCTAssertNil(s.tasks.first?.path)
    }
}

extension WindowSessionTests {
    @MainActor
    func testCancelOnlyOneFormat() async throws {
        let s = try await session("""
        if method == 'download':
            send(id=id, result=dict(taskId=tid))
        else:
            send(event='task', taskId='2', status='delivered', path='/sample.m4a')
            send(id=id, result=dict(accepted=True))
            send(event='task', taskId=p['taskId'], status='cancelled')
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        let card = try XCTUnwrap(s.cards.first)
        s.download(card)
        s.download(card)
        s.select(card, formatID: "a")
        s.download(s.cards[0])
        XCTAssertEqual(s.tasks.map(\.formatID), ["a", "v"])
        try await waitFor { s.tasks.allSatisfy(\.canCancel) }
        s.cancel(try XCTUnwrap(s.tasks.last))
        XCTAssertEqual(s.tasks.last?.status, .cancelling)
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(s.tasks.map(\.status), [.delivered, .cancelled])
    }
}

extension WindowSessionTests {
    @MainActor
    func testDuplicateNeedsConfirmationAfterChangingDirectory() async throws {
        let s = try await session("""
        send(id=id, result=dict(taskId=tid))
        path = pathlib.Path(p['directory']) / ('copy ' + tid + '.mp4')
        path.write_bytes(b'file')
        send(event='task', taskId=tid, status='delivered', path=str(path))
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        let first = try XCTUnwrap(s.cards.first)
        let original = s.directory
        s.download(first)
        let other = original.appendingPathComponent("中文 路径")
        try FileManager.default.createDirectory(at: other, withIntermediateDirectories: false)
        s.changeDirectory(other)
        try await waitFor { s.activeCount == 0 }
        s.download(first)
        XCTAssertEqual(s.duplicate?.id, s.tasks.first?.id)
        s.duplicate = nil
        XCTAssertEqual(s.tasks.count, 1)
        s.download(first)
        s.anotherCopy()
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(s.tasks.map(\.directory.path), [other.path, original.path])
        XCTAssertNil(s.duplicate)
    }
}

extension WindowSessionTests {
    @MainActor
    func testKilledEngineKeepsConfirmedTasksWithoutReplay() async throws {
        let s = try await session("""
        send(id=id, result=dict(taskId=tid))
        if number == 1:
            send(event='task', taskId=tid, status='delivered', path='/sample.mp4')
        else:
            os._exit(1)
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        s.download(try XCTUnwrap(s.cards.first))
        s.download(try XCTUnwrap(s.cards.last))
        try await waitFor { s.disconnected }
        XCTAssertEqual(s.tasks.map(\.status), [.unknown, .delivered])
        XCTAssertTrue(s.cards.allSatisfy(\.expired))
        s.start()
        try await waitFor { s.ready }
        s.reparse(s.cards[0])
        try await waitFor { !s.parsing }
        XCTAssertEqual(s.cards.filter { !$0.expired }.count, 2)
        XCTAssertEqual(s.tasks.map(\.status), [.unknown, .delivered])
        XCTAssertEqual(s.activeCount, 0)
    }
}

extension WindowSessionTests {
    @MainActor
    func testRetryRestoresOriginalSelectionOnlyForConfirmedFailure() async throws {
        let s = try await session("""
        send(id=id, result=dict(taskId=tid))
        send(event='task', taskId=tid, status='failed',
             code='network_failed' if number == 1 else 'unknown_outcome')
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        let first = try XCTUnwrap(s.cards.first)
        let original = s.directory
        s.download(first)
        try await waitFor { s.activeCount == 0 }
        let failed = try XCTUnwrap(s.tasks.first)
        XCTAssertTrue(failed.canRetry)
        s.select(first, formatID: "a")
        s.changeDirectory(original.deletingLastPathComponent())
        s.retry(failed)
        s.retry(failed)
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(s.tasks.map(\.formatID), ["v", "v"])
        XCTAssertEqual(s.tasks.first?.directory, original)
        XCTAssertEqual(s.tasks.first?.status, .unknown)
        XCTAssertFalse(s.tasks.contains(where: \.canRetry))
        s.retry(failed)
        s.retry(s.tasks[0])
        XCTAssertEqual(s.tasks.count, 2)
    }

    @MainActor
    func testClearDisablesRetryForExistingFailedTasks() async throws {
        let s = try await session("""
        send(id=id, result=dict(taskId=tid))
        send(event='task', taskId=tid, status='failed', code='network_failed')
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        s.download(try XCTUnwrap(s.cards.first))
        try await waitFor { s.activeCount == 0 }
        let failed = try XCTUnwrap(s.tasks.first)
        XCTAssertTrue(failed.canRetry)
        s.clear()
        XCTAssertFalse(s.tasks[0].canRetry)
        s.retry(s.tasks[0])
        XCTAssertEqual(s.tasks.count, 1)
    }

    @MainActor
    func testClearBeforeFailureOrRejectionKeepsRetryDisabled() async throws {
        let s = try await session("""
        if number == 1:
            send(id=id, result=dict(taskId=tid))
            send(event='task', taskId=tid, status='failed', code='network_failed')
        else:
            send(id=id, error=dict(code='busy'))
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        s.downloadAll()
        // Clear before the main actor can receive either download reply.
        s.clear()
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(s.tasks.map(\.status), [.failed, .failed])
        XCTAssertFalse(s.tasks.contains(where: \.canRetry))
    }

    @MainActor
    func testCardExpiryDisablesRetryForEarlierAndLaterFailures() async throws {
        let s = try await session("""
        if p['formatId'] == 'v':
            send(id=id, result=dict(taskId=tid))
            if number == 1:
                send(event='task', taskId=tid, status='failed', code='network_failed')
            else:
                pending = tid
        else:
            send(id=id, error=dict(code='invalid_selection'))
            if number == 4:
                send(event='task', taskId=pending, status='failed', code='network_failed')
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        s.downloadAll()
        try await waitFor { s.tasks.last?.canRetry == true && s.tasks.first?.canCancel == true }
        for card in s.cards { s.select(card, formatID: "a") }
        s.downloadAll()
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(s.cards.map(\.expired), [true, true])
        XCTAssertEqual(s.tasks.map(\.status), [.failed, .failed, .failed, .failed])
        XCTAssertFalse(s.tasks.contains(where: \.canRetry))
    }
}

extension WindowSessionTests {
    @MainActor
    func testBatchPartialRejectionDoesNotResubmitOrFollowNewCards() async throws {
        let s = try await session("""
        if number == 1:
            send(id=id, result=dict(taskId=tid))
            send(event='task', taskId=tid, status='failed', code='network_failed')
        else:
            send(id=id, error=dict(code='busy'))
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        s.input = "http://127.0.0.1/B"
        s.parse()
        s.downloadAll()
        XCTAssertEqual(s.activeCount, 2)
        try await waitFor { !s.parsing && s.activeCount == 0 }
        XCTAssertEqual(s.tasks.map(\.title), ["A1", "A0"])
        XCTAssertEqual(s.cards.count, 4)
        XCTAssertEqual(s.batch?.accepted, 1)
        XCTAssertEqual(s.batch?.rejected, 1)
        XCTAssertFalse(s.batchSummary.isEmpty)
        s.downloadAll()
        XCTAssertEqual(s.batch?.skipped, 2)
        s.clear()
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(s.tasks.count, 4)
        XCTAssertEqual(s.batch?.rejected, 2)
        XCTAssertTrue(s.batchSummary.isEmpty)
    }
}

extension WindowSessionTests {
    @MainActor
    func testPartialTimeoutAllowsNewParseOfSameURL() async throws {
        let s = try await session()
        s.input = "http://127.0.0.1/slow"
        s.parse()
        try await waitFor { !s.parsing }
        XCTAssertEqual(s.cards.first?.item.title, "partial")
        s.parse()
        try await waitFor { !s.parsing }
        XCTAssertEqual(s.cards.prefix(2).map(\.item.title), ["slow0", "slow1"])
    }
}

extension WindowSessionTests {
    @MainActor
    func testShutdownWaitsForInterruptionAndProcessExit() async throws {
        let s = try await session("""
        pathlib.Path(p['directory'], 'pid').write_text(str(os.getpid()))
        active.add(tid)
        send(id=id, result=dict(taskId=tid))
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        s.download(try XCTUnwrap(s.cards.first))
        try await waitFor { s.tasks.first?.canCancel == true }
        let marker = s.directory.appendingPathComponent("pid")
        let pid = try XCTUnwrap(Int32(String(contentsOf: marker, encoding: .utf8)))
        XCTAssertEqual(kill(pid, 0), 0)
        var stopped = false
        s.shutdown { stopped = true }
        try await waitFor { stopped }
        XCTAssertEqual(kill(pid, 0), -1)
        XCTAssertEqual(errno, ESRCH)
        XCTAssertEqual(s.activeCount, 0)
        XCTAssertEqual(s.tasks.first?.status, .failed)
        XCTAssertFalse(s.disconnected)
        XCTAssertNil(s.tasks.first?.path)
    }

    @MainActor
    func testOccupiedDefaultFolderPreservesFile() async throws {
        let s = try await session()
        let original = Data("occupied".utf8)
        let path = URL(fileURLWithPath: s.directory.path, isDirectory: false)
        try original.write(to: path)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        let notice = s.notice
        s.download(try XCTUnwrap(s.cards.first))
        XCTAssertTrue(s.tasks.isEmpty)
        XCTAssertNotEqual(s.notice, notice)
        XCTAssertEqual(try Data(contentsOf: path), original)
    }
}

extension WindowSessionTests {
    @MainActor
    func testNotificationsFollowSubmittedTasksThroughDisconnect() async throws {
        let s = try await session("""
        send(id=id, result=dict(taskId=tid))
        send(event='task', taskId=tid, status='progress', progress=1)
        if number == 1:
            send(event='task', taskId=tid, status='delivered', path='/private-title.mp4')
        else:
            os._exit(1)
        """)
        var events = [UUID: [DownloadStatus]]()
        s.onDownloadStatus = { id, status in events[id, default: []].append(status) }
        s.input = "http://127.0.0.1/private-title"
        s.parse()
        try await waitFor { !s.parsing }
        XCTAssertTrue(events.isEmpty)
        s.downloadAll()
        let first = try XCTUnwrap(s.tasks.last?.id)
        let second = try XCTUnwrap(s.tasks.first?.id)
        XCTAssertEqual(events, [first: [.submitting], second: [.submitting]])
        try await waitFor { s.disconnected }
        XCTAssertEqual(events, [first: [.submitting, .delivered], second: [.submitting, .unknown]])
    }
}
