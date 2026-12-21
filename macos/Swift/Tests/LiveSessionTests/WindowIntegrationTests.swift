import XCTest
@testable import LiveSession

// Same operations as the window, with real Swift/Python pipes and disposable
// HTTP sources. Only the external site and system proxy settings are replaced.
final class WindowIntegrationTests: XCTestCase {
    let root = (0..<5).reduce(URL(fileURLWithPath: #filePath)) { url, _ in url.deletingLastPathComponent() }
    let work = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    let control = Pipe()
    var port = 0
    var samples: URL { work.appendingPathComponent("samples") }

    @MainActor
    func waitFor(file: StaticString = #filePath, line: UInt = #line, _ condition: () -> Bool) async throws {
        let end = ContinuousClock.now + .seconds(15)
        while !condition() {
            guard ContinuousClock.now < end else {
                XCTFail("Expected window state was not reached", file: file, line: line)
                throw CancellationError()
            }
            try await Task.sleep(for: .milliseconds(20))
        }
    }

    @MainActor
    func launch(withPeer: Bool = false, persistent: Bool = false, failSave: Bool = false,
                strongSample: Bool = false, accessSample: Bool = false) async throws -> WindowSession {
        let fm = FileManager.default
        try fm.createDirectory(at: work, withIntermediateDirectories: true)
        let home = work
        addTeardownBlock { try fm.removeItem(at: home) }
        let server = Process()
        server.executableURL = root.appendingPathComponent(".venv-macos/bin/python")
        server.arguments = ["-I", "-B", root.appendingPathComponent("macos/tests/window_samples.py").path, work.path]
        if withPeer { server.arguments?.append("--peer") }
        if strongSample {
            let script = """
            import json, sys
            from pathlib import Path
            sys.path.insert(0, sys.argv[1])
            from macos.tests.test_media_network import controlled_root
            from macos.tests.resume_samples import ResumeSamples
            work = Path(sys.argv[2])
            (work / 'settings').write_text('{}')
            controlled_root(work / 'engine', work / 'settings')
            with ResumeSamples(seconds=5) as sample:
                (work / 'source').write_bytes(sample.payload)
                (work / 'port.tmp').write_text(sample.url.split(':')[-1].split('/')[0])
                (work / 'port.tmp').rename(work / 'port')
                for cmd in sys.stdin:
                    if cmd.strip() == 'restart':
                        # The first writer has exited. The fixture reads the recorded
                        # intervals only to compute an independent expected request set.
                        import sqlite3
                        db = sqlite3.connect((work / 'library/library.sqlite').as_uri() + '?mode=ro', uri=True)
                        row, = db.execute("SELECT data FROM jobs WHERE status='paused'").fetchone()
                        db.close()
                        regions = json.loads(row)['checkpoint']['regions']
                        (work / 'saved').write_text(json.dumps([[lo, end] for lo, end, _ in regions]))
                        sample.requests.clear()
                        sample.seconds = .2
                        (work / 'restarting').touch()
                    else:
                        (work / 'trace.tmp').write_text(json.dumps(sample.requests))
                        (work / 'trace.tmp').rename(work / 'trace')
            """
            server.arguments = ["-I", "-B", "-c", script, root.path, work.path]
        }
        server.standardInput = control
        server.environment = ["HOME": work.path, "TMPDIR": work.path, "NO_PROXY": "*"]
        try server.run()
        let handle = control.fileHandleForWriting
        addTeardownBlock {
            try handle.close()
            server.waitUntilExit()
            XCTAssertEqual(server.terminationStatus, 0)
        }
        let file = work.appendingPathComponent("port")
        try await waitFor { fm.fileExists(atPath: file.path) || !server.isRunning }
        port = try XCTUnwrap(Int(String(contentsOf: file, encoding: .utf8)))
        if accessSample {
            let wrapper = work.appendingPathComponent("engine/macos/engine/media_engine.py")
            let code = try String(contentsOf: wrapper, encoding: .utf8)
            try code.replacingOccurrences(of: "media_engine.main()",
                                          with: "os.environ['VD_MEDIA_LOOPBACK_ONLY']='1'\nmedia_engine.main()")
                .write(to: wrapper, atomically: true, encoding: .utf8)
        }
        if failSave {
            let wrapper = work.appendingPathComponent("engine/macos/engine/media_engine.py")
            let code = try String(contentsOf: wrapper, encoding: .utf8)
            let fault = """
            from macos.engine.media_jobs import Jobs
            from macos.engine.media_core import MediaError
            original = Jobs.finish
            def fault(*args, **kwargs):
                Jobs.finish = original
                raise MediaError("library_write")
            Jobs.finish = fault
            media_engine.main()
            """
            try code.replacingOccurrences(of: "media_engine.main()", with: fault)
                .write(to: wrapper, atomically: true, encoding: .utf8)
        }
        return try await connect(persistent: persistent)
    }

    @MainActor
    func connect(persistent: Bool, held: Bool = false, auth: (any AuthTransport)? = nil) async throws -> WindowSession {
        let library = work.resolvingSymlinksInPath().appendingPathComponent("library")
        let session = WindowSession(root: work.appendingPathComponent("engine"), downloadsFolder: work,
                                    library: persistent ? library : nil, allowLoopbackSamples: persistent, auth: auth)
        addTeardownBlock {
            await withCheckedContinuation { continuation in
                Task { @MainActor in session.shutdown { continuation.resume() } }
            }
        }
        session.start()
        try await waitFor { session.disconnected || session.ready }
        XCTAssertEqual(session.ready, !held, session.notice)
        XCTAssertEqual(session.disconnected, held)
        return session
    }

    @MainActor
    func parse(_ path: String, in session: WindowSession, on origin: Int? = nil) async throws -> ResultCard {
        session.input = "分享 http://127.0.0.1:\(origin ?? port)/\(path)"
        session.parse()
        try await waitFor { !session.parsing }
        return try XCTUnwrap(session.cards.first, session.notice)
    }

    @MainActor
    func testRealSelectionAndPublication() async throws {
        let s = try await launch()
        let first = try await parse("multi.html", in: s)
        XCTAssertEqual(s.cards.count, 2)
        XCTAssertEqual(first.formatID, first.item.formats.first?.formatId)
        s.download(first)
        try await waitFor { s.activeCount == 0 }
        let task = try XCTUnwrap(s.tasks.first)
        XCTAssertEqual(task.status, .delivered, task.message)
        let actual = URL(fileURLWithPath: try XCTUnwrap(task.path))
        XCTAssertEqual(actual.deletingLastPathComponent().path, s.directory.path)
        XCTAssertEqual(try Data(contentsOf: actual), try Data(contentsOf: samples.appendingPathComponent("clip.mp4")))
        try FileManager.default.moveItem(at: actual, to: work.appendingPathComponent("moved.mp4"))
        s.open(task)
        XCTAssertFalse(s.notice.isEmpty)
    }
}

extension WindowIntegrationTests {
    private func tracks(_ task: DownloadTask) throws -> [String] {
        let probe = Process(), out = Pipe()
        probe.executableURL = root.appendingPathComponent("ffmpeg/ffprobe")
        probe.standardOutput = out
        probe.arguments = ["-v", "error", "-of", "csv=p=0", "-show_entries", "stream=codec_type",
                           try XCTUnwrap(task.path)]
        try probe.run()
        let data = out.fileHandleForReading.readDataToEndOfFile()
        probe.waitUntilExit()
        XCTAssertEqual(probe.terminationStatus, 0)
        return String(decoding: data, as: UTF8.self).split(separator: "\n").map(String.init).sorted()
    }

    @MainActor
    func testBothFormatsStayBound() async throws {
        let s = try await launch()
        let first = try await parse("manifest.mpd", in: s)
        let audio = try XCTUnwrap(first.item.formats.first { $0.kind == "audio" })
        s.download(first)
        s.download(first)
        s.select(first, formatID: audio.formatId)
        s.download(try XCTUnwrap(s.cards.first))
        XCTAssertEqual(s.tasks.count, 2)
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(try tracks(XCTUnwrap(s.tasks.first { $0.formatID == first.formatID })), ["audio", "video"])
        XCTAssertEqual(try tracks(XCTUnwrap(s.tasks.first { $0.formatID == audio.formatId })), ["audio"])
    }

    @MainActor
    func testGapIsVisibleOnlyOnAffectedFile() async throws {
        let s = try await launch()
        let first = try await parse("sample.m3u8", in: s)
        s.download(first)
        try await waitFor { s.activeCount == 0 }
        let partial = try XCTUnwrap(s.tasks.first)
        XCTAssertEqual(partial.status, .incomplete, partial.message)
        XCTAssertTrue(partial.message.contains("1"))
        XCTAssertEqual(try tracks(partial), ["audio", "video"])
        try FileManager.default.moveItem(at: samples.appendingPathComponent("withheld.ts"),
                                        to: samples.appendingPathComponent("sample2.ts"))
        s.clear()
        let second = try await parse("sample.m3u8", in: s)
        s.download(second)
        try await waitFor { s.activeCount == 0 }
        let fixed = try XCTUnwrap(s.tasks.first)
        XCTAssertEqual(fixed.status, .delivered, fixed.message)
        XCTAssertNotEqual(partial.path, fixed.path)
        XCTAssertEqual(s.tasks.last?.status, .incomplete)
    }

    @MainActor
    func testCancelFirstOfTwoActiveTransfers() async throws {
        try await checkCancellation(cancelFirst: true)
    }

    @MainActor
    func testCancelSecondOfTwoActiveTransfers() async throws {
        try await checkCancellation(cancelFirst: false)
    }

    @MainActor
    private func checkCancellation(cancelFirst: Bool) async throws {
        let s = try await launch(withPeer: true)
        let peerPort = try XCTUnwrap(Int(String(contentsOf: work.appendingPathComponent("peer.port"), encoding: .utf8)))
        let first = try await parse("slow.mp4", in: s)
        let second = try await parse("slow.mp4", in: s, on: peerPort)
        XCTAssertNotEqual(first.id, second.id)
        let original = try Data(contentsOf: samples.appendingPathComponent("slow.mp4"))
        let peer = try Data(contentsOf: work.appendingPathComponent("peer.mp4"))
        XCTAssertNotEqual(original, peer)

        s.download(first)
        s.download(second)
        try await waitFor {
            s.tasks.count == 2 && s.tasks.allSatisfy { $0.status == .downloading && ($0.downloaded ?? 0) > 0 }
        }
        let target = try XCTUnwrap(s.tasks.first { $0.cardID == (cancelFirst ? first.id : second.id) })
        let survivor = try XCTUnwrap(s.tasks.first { $0.cardID == (cancelFirst ? second.id : first.id) })
        s.cancel(target)
        XCTAssertEqual(s.tasks.first { $0.id == target.id }?.status, .cancelling)
        // The next parse uses the same engine pipe. Wait for its response before releasing either body.
        _ = try await parse("clip.mp4", in: s)
        XCTAssertEqual(s.cards.count, 3)
        XCTAssertEqual(s.tasks.first { $0.id == survivor.id }?.status, .downloading)
        try control.fileHandleForWriting.write(contentsOf: Data("release\n".utf8))
        try await waitFor { s.activeCount == 0 }
        let cancelled = try XCTUnwrap(s.tasks.first { $0.id == target.id })
        let delivered = try XCTUnwrap(s.tasks.first { $0.id == survivor.id })
        XCTAssertEqual(cancelled.status, .cancelled)
        XCTAssertTrue(cancelled.path == nil)
        XCTAssertEqual(delivered.status, .delivered)
        await withCheckedContinuation { continuation in s.shutdown { continuation.resume() } }
        let files = try FileManager.default.contentsOfDirectory(at: s.directory, includingPropertiesForKeys: nil)
        XCTAssertEqual(files.count, 1)
        let file = try XCTUnwrap(files.first)
        let receipt = URL(fileURLWithPath: try XCTUnwrap(delivered.path))
        XCTAssertTrue(file.resolvingSymlinksInPath().path == receipt.resolvingSymlinksInPath().path)
        XCTAssertEqual(try Data(contentsOf: receipt), cancelFirst ? peer : original)
    }

    @MainActor
    func testCancelWhilePeerDelivers() async throws {
        let s = try await launch()
        let slow = try await parse("slow.mp4", in: s)
        s.download(slow)
        try await waitFor { (s.tasks.first?.downloaded ?? 0) > 0 }
        let held = try XCTUnwrap(s.tasks.first)
        let other = try await parse("other.mp4", in: s)
        s.download(other)
        s.cancel(held)
        try await waitFor { s.tasks.first?.status == .delivered }
        try control.fileHandleForWriting.write(contentsOf: Data("release\n".utf8))
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(s.tasks.last?.status, .cancelled)
        let path = try XCTUnwrap(s.tasks.first?.path)
        XCTAssertEqual(try Data(contentsOf: URL(fileURLWithPath: path)),
                       try Data(contentsOf: samples.appendingPathComponent("other.mp4")))
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: s.directory.path).count, 1)
    }
}

extension WindowIntegrationTests {
    @MainActor
    func testDisconnectPreservesOnlyConfirmedOutcomes() async throws {
        let s = try await launch()
        let first = try await parse("clip.mp4", in: s)
        s.download(first)
        try await waitFor { s.tasks.first?.status == .delivered }
        let saved = try XCTUnwrap(s.tasks.first?.path)
        let other = try await parse("slow.mp4", in: s)
        s.download(other)
        try await waitFor { (s.tasks.first?.downloaded ?? 0) > 0 }
        // Only the disposable launcher's child can have written this private marker.
        let pid = try XCTUnwrap(Int32(String(contentsOf: work.appendingPathComponent("engine/engine.pid"),
                                             encoding: .utf8)))
        guard pid > 1 else { throw CancellationError() }
        XCTAssertEqual(kill(pid, SIGKILL), 0)
        try await waitFor { s.disconnected }
        XCTAssertEqual(s.tasks.first?.status, .unknown)
        XCTAssertEqual(s.tasks.last?.status, .delivered)
        XCTAssertFalse(s.tasks[0].canRetry)
        s.start()
        try await waitFor { s.ready }
        XCTAssertTrue(s.cards.allSatisfy(\.expired))
        _ = try await parse("other.mp4", in: s)
        XCTAssertEqual(s.tasks.count, 2)
        XCTAssertEqual(s.activeCount, 0)
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: s.directory.path).count, 1)
        XCTAssertEqual(try Data(contentsOf: URL(fileURLWithPath: saved)),
                       try Data(contentsOf: samples.appendingPathComponent("clip.mp4")))
    }

    @MainActor
    func testChangeDirectoryAndCopyWithoutReplacing() async throws {
        let s = try await launch()
        let original = s.directory
        let other = work.appendingPathComponent("视频 目录")
        try FileManager.default.createDirectory(at: other, withIntermediateDirectories: false)
        let held = try await parse("slow.mp4", in: s)
        s.download(held)
        try await waitFor { (s.tasks.first?.downloaded ?? 0) > 0 }
        s.changeDirectory(other)
        let next = try await parse("other.mp4", in: s)
        s.download(next)
        try control.fileHandleForWriting.write(contentsOf: Data("release\n".utf8))
        try await waitFor { s.activeCount == 0 }
        let first = try XCTUnwrap(s.tasks.first)
        let oldPath = URL(fileURLWithPath: try XCTUnwrap(s.tasks.last?.path))
        XCTAssertEqual(oldPath.deletingLastPathComponent().path, original.path)
        XCTAssertEqual(try Data(contentsOf: oldPath), try Data(contentsOf: samples.appendingPathComponent("slow.mp4")))
        s.download(next)
        XCTAssertEqual(s.duplicate?.id, first.id)
        s.anotherCopy()
        try await waitFor { s.activeCount == 0 }
        let copies = try FileManager.default.contentsOfDirectory(at: other, includingPropertiesForKeys: nil)
        XCTAssertEqual(copies.count, 2)
        XCTAssertNotEqual(s.tasks.first?.path, first.path)
        for file in copies {
            XCTAssertEqual(try Data(contentsOf: file), try Data(contentsOf: samples.appendingPathComponent("other.mp4")))
        }
    }
}

extension WindowIntegrationTests {
    @MainActor
    func testRetryUsesNewProxyButOriginalSelectionAndFolder() async throws {
        let s = try await launch()
        let original = s.directory
        func use(_ route: String) throws {
            let port = try String(contentsOf: work.appendingPathComponent(route + ".port"), encoding: .utf8)
            let settings = #"{"HTTPEnable":1,"HTTPProxy":"127.0.0.1","HTTPPort":\#(port)}"#
            try settings.write(to: work.appendingPathComponent("settings"), atomically: true, encoding: .utf8)
        }
        try use("allowed")
        s.input = "http://window.invalid/source.mp4"
        s.parse()
        try await waitFor { !s.parsing }
        let card = try XCTUnwrap(s.cards.first, s.notice)
        try FileManager.default.removeItem(at: work.appendingPathComponent("allowed"))
        try use("denied")
        s.download(card)
        try await waitFor { s.activeCount == 0 }
        let failed = try XCTUnwrap(s.tasks.first)
        XCTAssertEqual(failed.status, .failed)
        XCTAssertTrue(failed.canRetry)
        XCTAssertTrue(FileManager.default.fileExists(atPath: work.appendingPathComponent("denied").path))
        s.changeDirectory(work)
        try use("allowed")
        s.retry(failed)
        s.retry(failed)
        try await waitFor { s.activeCount == 0 }
        XCTAssertTrue(FileManager.default.fileExists(atPath: work.appendingPathComponent("allowed").path))
        XCTAssertEqual(s.tasks.count, 2)
        let copy = try XCTUnwrap(s.tasks.first)
        XCTAssertEqual(copy.status, .delivered, copy.message)
        XCTAssertEqual(copy.formatID, card.formatID)
        let actual = URL(fileURLWithPath: try XCTUnwrap(copy.path))
        XCTAssertEqual(actual.deletingLastPathComponent().path, original.path)
        XCTAssertEqual(try Data(contentsOf: actual), try Data(contentsOf: samples.appendingPathComponent("clip.mp4")))
        XCTAssertEqual(try tracks(copy), ["audio", "video"])
    }

    @MainActor
    func testBatchKeepsDistinctFilesAfterClear() async throws {
        let s = try await launch()
        _ = try await parse("multi.html", in: s)
        try await waitFor { s.cards.contains { $0.cover != nil } }
        s.downloadAll()
        s.downloadAll()
        XCTAssertEqual(s.tasks.count, 2)
        s.clear()
        try await waitFor { s.activeCount == 0 }
        XCTAssertTrue(s.cards.isEmpty)
        let delivered = try s.tasks.map { try Data(contentsOf: URL(fileURLWithPath: XCTUnwrap($0.path))) }
        XCTAssertEqual(Set(delivered).count, 2)
        for name in ["clip.mp4", "other.mp4"] {
            XCTAssertTrue(try delivered.contains(Data(contentsOf: samples.appendingPathComponent(name))))
        }
    }

    @MainActor
    func testConcurrentSameNamePreservesOriginal() async throws {
        let s = try await launch()
        let fm = FileManager.default
        let clip = try await parse("clip.mp4", in: s)
        s.download(clip)
        try await waitFor { s.activeCount == 0 }
        let path = URL(fileURLWithPath: try XCTUnwrap(s.tasks.first?.path))
        let original = Data("用户已有同名文件".utf8)
        try original.write(to: path, options: .atomic)
        s.clear()
        try fm.createDirectory(at: samples.appendingPathComponent("mirror"), withIntermediateDirectories: false)
        try fm.copyItem(at: samples.appendingPathComponent("other.mp4"),
                        to: samples.appendingPathComponent("mirror/clip.mp4"))
        _ = try await parse("clip.mp4", in: s)
        _ = try await parse("mirror/clip.mp4", in: s)
        s.downloadAll()
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(try Data(contentsOf: path), original)
        XCTAssertEqual(try fm.contentsOfDirectory(atPath: s.directory.path).count, 3)
        XCTAssertEqual(Set(s.tasks.compactMap(\.path)).count, 3)
        for card in s.cards {
            let result = try XCTUnwrap(s.tasks.first { $0.cardID == card.id })
            let url = URL(fileURLWithPath: try XCTUnwrap(result.path))
            let origin = card.id == s.cards.first?.id ? "other.mp4" : "clip.mp4"
            XCTAssertEqual(try Data(contentsOf: url), try Data(contentsOf: samples.appendingPathComponent(origin)))
        }
    }
}

extension WindowIntegrationTests {
    @MainActor
    func testAudioAfterMetadataChange() async throws {
        let session = try await launch()
        let card = try await parse("manifest.mpd", in: session)
        let audio = try XCTUnwrap(card.item.formats.first { $0.kind == "audio" })
        session.select(card, formatID: audio.formatId)
        session.download(try XCTUnwrap(session.cards.first))
        try await waitFor { session.activeCount == 0 }
        let task = try XCTUnwrap(session.tasks.first)
        let path = try XCTUnwrap(task.path)
        XCTAssertEqual(try tracks(task), ["audio"])
        var actions = [Bool]()
        session.presentFile = { file, reveal in
            XCTAssertEqual(file.path, path)
            actions.append(reveal)
            return true
        }
        session.open(task)
        XCTAssertEqual(actions, [false])
        // An ordinary player can add a last-used attribute after the first open.
        // Use a synthetic attribute and never touch actual usage history.
        XCTAssertEqual(setxattr(path, "dev.test.last-used", "x", 1, 0, 0), 0)
        for reveal in [true, false] {
            session.notice = ""
            session.open(task, reveal: reveal)
            try await waitFor { session.checkingFiles.isEmpty }
            XCTAssertEqual(actions.last, reveal, session.notice)
        }
        XCTAssertEqual(actions, [false, true, false])
        XCTAssertEqual(setxattr(path, "dev.test.last-used", "y", 1, 0, 0), 0)
        session.open(task)
        await withCheckedContinuation { continuation in session.shutdown { continuation.resume() } }
        try await waitFor { session.checkingFiles.isEmpty }
        XCTAssertEqual(actions, [false, true, false], "Quit must not launch another player")
    }

    @MainActor
    func testTamperedOrReplacedDelivery() async throws {
        let session = try await launch()
        let card = try await parse("clip.mp4", in: session)
        session.download(card)
        try await waitFor { session.activeCount == 0 }
        let task = try XCTUnwrap(session.tasks.first)
        let path = try XCTUnwrap(task.path)
        let file = URL(fileURLWithPath: path)
        let bytes = try Data(contentsOf: file)
        let original = try XCTUnwrap(task.receipt)
        var before = stat()
        XCTAssertEqual(lstat(path, &before), 0)
        let times = [before.st_atimespec, before.st_mtimespec]
        session.presentFile = { _, _ in XCTFail("Unverified file reached the system opener"); return false }

        // Change just one byte on the same inode and put the original mtime back.
        let handle = try FileHandle(forWritingTo: file)
        try handle.write(contentsOf: Data([bytes[0] ^ 1]))
        try handle.close()
        XCTAssertEqual(utimensat(AT_FDCWD, path, times, 0), 0)
        let changed = try XCTUnwrap(FileIdentity(file))
        XCTAssertEqual(changed.inode, original.inode)
        XCTAssertEqual(changed.modified, original.modified)
        XCTAssertNotEqual(changed.changed, original.changed)
        session.open(task, reveal: true)
        try await waitFor { session.checkingFiles.isEmpty }
        XCTAssertTrue(session.notice.contains("替换"))

        // Even identical bytes with the original mtime cannot replace the receipt's file.
        try FileManager.default.moveItem(at: file, to: work.appendingPathComponent("aside.mp4"))
        try bytes.write(to: file)
        XCTAssertEqual(utimensat(AT_FDCWD, path, times, 0), 0)
        XCTAssertNotEqual(FileIdentity(file)?.inode, original.inode)
        session.notice = ""
        session.open(task)
        try await waitFor { session.checkingFiles.isEmpty }
        XCTAssertTrue(session.notice.contains("替换"))
    }
}

extension WindowIntegrationTests {
    @MainActor
    func testLibraryRestoresDestinationAndRejectsSecondWriter() async throws {
        let first = try await launch(persistent: true)
        let held = try await connect(persistent: true, held: true)
        XCTAssertFalse(held.ready)
        XCTAssertTrue(held.notice.contains("实例"))
        let folder = work.appendingPathComponent("选择的目录", isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
        first.changeDirectory(folder)
        try await waitFor { !first.savingSettings }
        XCTAssertEqual(first.directory.path, folder.path)
        await withCheckedContinuation { done in first.shutdown { done.resume() } }
        let next = try await connect(persistent: true)
        XCTAssertEqual(next.directory.path, folder.path)
        let card = try await parse("multi.html", in: next)
        next.download(card)
        try await waitFor { next.activeCount == 0 }
        let task = try XCTUnwrap(next.tasks.first)
        XCTAssertEqual(task.status, .delivered, task.message)
        let actual = URL(fileURLWithPath: try XCTUnwrap(task.path))
        XCTAssertEqual(actual.deletingLastPathComponent().path, folder.path)
        XCTAssertEqual(try Data(contentsOf: actual), try Data(contentsOf: samples.appendingPathComponent("clip.mp4")))
        next.resetDirectory()
        try await waitFor { !next.savingSettings }
        XCTAssertTrue(next.usesDefaultDirectory)
        XCTAssertEqual(next.tasks.first?.directory.path, folder.path)
    }
}

extension WindowIntegrationTests {
    @MainActor
    func testInterruptedJobSurvivesClearAndReopenWithoutReplay() async throws {
        let s = try await launch(persistent: true)
        s.useQualityInName(false)
        try await waitFor { !s.savingSettings }
        let card = try await parse("slow.mp4", in: s)
        XCTAssertEqual(s.basename(card), card.format?.basenameTitle)
        s.rename(card, to: "自定标题")
        let edited = try XCTUnwrap(s.cards.first)
        s.download(edited)
        s.download(edited)
        s.clear()
        try await waitFor { (s.tasks.first?.downloaded ?? 0) > 0 }
        XCTAssertEqual(s.tasks.count, 1)
        let job = try XCTUnwrap(s.tasks.first?.jobID)
        let pid = try XCTUnwrap(Int32(String(contentsOf: work.appendingPathComponent("engine/engine.pid"),
                                             encoding: .utf8)))
        guard pid > 1, kill(pid, SIGKILL) == 0 else { return XCTFail("Cannot stop fixture engine") }
        try await waitFor { s.disconnected }
        XCTAssertNotNil(s.shutdownIssue)
        let reopened = try await connect(persistent: true)
        try await waitFor { !reopened.loadingJobs }
        XCTAssertEqual(reopened.tasks.map(\.jobID), [job])
        XCTAssertEqual(reopened.tasks.first?.status, .failed)
        XCTAssertEqual(reopened.tasks.first?.basename, "自定标题")
        XCTAssertFalse(reopened.includesQuality)
        XCTAssertEqual(reopened.activeCount, 0)
        XCTAssertTrue(reopened.cards.isEmpty)
    }
}

extension WindowIntegrationTests {
    @MainActor
    func testRealCustomNameIsNumberedWithoutReplacingEarlierCopy() async throws {
        let s = try await launch(persistent: true)
        let card = try await parse("clip.mp4", in: s)
        XCTAssertEqual(s.basename(card), card.format?.basenameQuality)
        s.rename(card, to: "自定义文件名")
        let edited = try XCTUnwrap(s.cards.first)
        s.download(edited)
        try await waitFor { s.activeCount == 0 }
        let original = URL(fileURLWithPath: try XCTUnwrap(s.tasks.first?.path))
        XCTAssertEqual(original.lastPathComponent, "自定义文件名.mp4")
        let data = try Data(contentsOf: original)
        s.download(edited)
        XCTAssertNotNil(s.duplicate)
        s.anotherCopy()
        try await waitFor { s.activeCount == 0 }
        let copy = URL(fileURLWithPath: try XCTUnwrap(s.tasks.first?.path))
        XCTAssertNotEqual(copy, original)
        XCTAssertNotEqual(s.tasks.first?.jobID, s.tasks.last?.jobID)
        XCTAssertEqual(try Data(contentsOf: original), data)
        XCTAssertEqual(try Data(contentsOf: copy), data)
    }
}

extension WindowIntegrationTests {
    @MainActor
    func testRealPauseAndQuitRetainStoppedJobWhilePeerFinishes() async throws {
        let s = try await launch(persistent: true)
        let slow = try await parse("slow.mp4", in: s)
        s.download(slow)
        try await waitFor { (s.tasks.first?.downloaded ?? 0) > 0 }
        let active = try XCTUnwrap(s.tasks.first)
        s.clear()
        s.pause(active)
        XCTAssertEqual(s.tasks.first?.status, .pausing)
        let other = try await parse("other.mp4", in: s)
        s.download(other)
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(s.tasks.map(\.status), [.delivered, .paused])
        let file = URL(fileURLWithPath: try XCTUnwrap(s.tasks.first?.path))
        XCTAssertEqual(try Data(contentsOf: file), try Data(contentsOf: samples.appendingPathComponent("other.mp4")))
        await withCheckedContinuation { done in s.shutdown { done.resume() } }
        let next = try await connect(persistent: true)
        try await waitFor { !next.loadingJobs }
        XCTAssertEqual(next.tasks.map(\.jobID), [active.jobID])
        let paused = try XCTUnwrap(next.tasks.first)
        XCTAssertEqual(paused.status, .paused)
        next.cancel(paused)
        try await waitFor { next.activeCount == 0 }
        XCTAssertEqual(next.tasks.first?.status, .cancelled, next.notice)
        await withCheckedContinuation { done in next.shutdown { done.resume() } }
        let afterCancel = try await connect(persistent: true)
        try await waitFor { !afterCancel.loadingJobs }
        XCTAssertTrue(afterCancel.tasks.isEmpty)
        XCTAssertTrue(FileManager.default.fileExists(atPath: file.path))
    }
}

extension WindowIntegrationTests {
    @MainActor
    func testRealQuitWaitsForActiveJobToPauseBeforeReopen() async throws {
        let s = try await launch(persistent: true)
        let card = try await parse("slow.mp4", in: s)
        s.download(card)
        try await waitFor { (s.tasks.first?.downloaded ?? 0) > 0 }
        let job = try XCTUnwrap(s.tasks.first?.jobID)
        await withCheckedContinuation { done in s.shutdown { done.resume() } }
        XCTAssertEqual(s.tasks.first?.status, .paused)
        let next = try await connect(persistent: true)
        try await waitFor { !next.loadingJobs }
        XCTAssertEqual(next.tasks.map(\.jobID), [job])
        XCTAssertEqual(next.tasks.first?.status, .paused)
        XCTAssertEqual(next.activeCount, 0)
    }
}

extension WindowIntegrationTests {
    @MainActor
    func testPausedReopenAndExplicitRestartKeepOneJobAndNewAttempt() async throws {
        let s = try await launch(persistent: true)
        let slow = try await parse("slow.mp4", in: s)
        s.download(slow)
        try await waitFor { (s.tasks.first?.downloaded ?? 0) > 0 }
        s.pause(try XCTUnwrap(s.tasks.first))
        try await waitFor { s.tasks.first?.status == .paused }
        await withCheckedContinuation { done in s.shutdown { done.resume() } }
        let next = try await connect(persistent: true)
        try await waitFor { !next.loadingJobs }
        let paused = try XCTUnwrap(next.tasks.first)
        next.resume(paused)
        try await waitFor { next.tasks.first?.needsRestart == true }
        let stopped = try XCTUnwrap(next.tasks.first)
        XCTAssertEqual(next.activeCount, 0)
        XCTAssertEqual(stopped.jobID, paused.jobID)
        let newFolder = work.appendingPathComponent("重取", isDirectory: true)
        try FileManager.default.createDirectory(at: newFolder, withIntermediateDirectories: false)
        try control.fileHandleForWriting.write(contentsOf: Data("release\n".utf8))
        next.resume(stopped, directory: newFolder, fromStart: true)
        next.resume(stopped, directory: newFolder, fromStart: true)
        try await waitFor { next.activeCount == 0 }
        let done = try XCTUnwrap(next.tasks.first)
        XCTAssertEqual(done.status, .delivered, done.message)
        XCTAssertEqual(next.tasks.count, 1)
        XCTAssertEqual(done.jobID, paused.jobID)
        XCTAssertNotEqual(done.attemptID, paused.attemptID)
        let file = URL(fileURLWithPath: try XCTUnwrap(done.path))
        XCTAssertEqual(file.deletingLastPathComponent().path, newFolder.path)
        XCTAssertEqual(try Data(contentsOf: file), try Data(contentsOf: samples.appendingPathComponent("slow.mp4")))
    }
}

extension WindowIntegrationTests {
    @MainActor
    func testHistoryAcrossRestartChecksContentAndOnlyClearsRecords() async throws {
        let first = try await launch(persistent: true)
        let card = try await parse("clip.mp4", in: first)
        first.download(card)
        try await waitFor { first.activeCount == 0 }
        first.download(card)
        first.anotherCopy()
        try await waitFor { first.activeCount == 0 }
        XCTAssertEqual(first.tasks.count, 2)
        await withCheckedContinuation { done in first.shutdown { done.resume() } }
        let next = try await connect(persistent: true)
        next.refreshHistory()
        try await waitFor { !next.historyBusy }
        XCTAssertEqual(next.history.map(\.jobID), first.tasks.map(\.jobID), next.historyError)
        let newest = try XCTUnwrap(next.history.first)
        let original = try XCTUnwrap(next.history.last)
        let file = URL(fileURLWithPath: try XCTUnwrap(newest.path))
        var shown: [URL] = []
        next.presentFile = { url, _ in shown.append(url); return true }
        next.open(newest, reveal: true)
        try await waitFor { next.checkingFiles.isEmpty }
        XCTAssertEqual(shown, [file])
        let moved = work.appendingPathComponent("original.mp4")
        try FileManager.default.moveItem(at: file, to: moved)
        try FileManager.default.copyItem(at: moved, to: file)
        next.open(newest)
        try await waitFor { next.checkingFiles.isEmpty }
        XCTAssertEqual(shown.count, 1)
        XCTAssertTrue(next.notice.contains("替换"))
        next.removeHistory(newest)
        try await waitFor { !next.historyBusy }
        XCTAssertEqual(next.history.map(\.jobID), [original.jobID])
        next.clearHistory()
        try await waitFor { !next.historyBusy }
        await withCheckedContinuation { done in next.shutdown { done.resume() } }
        let last = try await connect(persistent: true)
        last.refreshHistory()
        try await waitFor { !last.historyBusy }
        XCTAssertTrue(last.history.isEmpty)
        XCTAssertTrue(last.historyError.isEmpty)
        for path in [moved.path, file.path, try XCTUnwrap(original.path)] {
            XCTAssertTrue(FileManager.default.fileExists(atPath: path))
        }
    }
}

extension WindowIntegrationTests {
    @MainActor
    func testQuitFailureLeavesWindowConnectedAndRetriesOnlySave() async throws {
        let s = try await launch(persistent: true, failSave: true)
        let card = try await parse("clip.mp4", in: s)
        s.download(card)
        try await waitFor { s.activeCount == 0 }
        let task = try XCTUnwrap(s.tasks.first)
        XCTAssertEqual(task.status, .unknown)
        await withCheckedContinuation { done in s.shutdown { done.resume() } }
        XCTAssertTrue(s.ready)
        XCTAssertFalse(s.disconnected)
        XCTAssertTrue(try XCTUnwrap(s.shutdownIssue).contains(task.title))
        await withCheckedContinuation { done in s.shutdown { done.resume() } }
        XCTAssertNil(s.shutdownIssue)
        XCTAssertFalse(s.ready)
        let next = try await connect(persistent: true)
        next.refreshHistory()
        try await waitFor { !next.historyBusy }
        XCTAssertEqual(next.history.map(\.jobID), [task.jobID])
    }
}

extension WindowIntegrationTests {
    @MainActor
    func testStrongEntityRelaunchFetchesOnlyVerifiedGaps() async throws {
        let s = try await launch(persistent: true, strongSample: true)
        let card = try await parse("sample.mp4", in: s)
        s.download(card)
        try await waitFor { (s.tasks.first?.downloaded ?? 0) >= 262144 }
        let active = try XCTUnwrap(s.tasks.first)
        s.pause(active)
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(s.tasks.first?.status, .paused)
        await withCheckedContinuation { done in s.shutdown { done.resume() } }
        try control.fileHandleForWriting.write(contentsOf: Data("restart\n".utf8))
        try await waitFor { FileManager.default.fileExists(atPath: work.appendingPathComponent("restarting").path) }
        let next = try await connect(persistent: true)
        try await waitFor { !next.loadingJobs }
        let stopped = try XCTUnwrap(next.tasks.first)
        XCTAssertEqual(stopped.jobID, active.jobID)
        next.resume(stopped)
        try await waitFor { next.activeCount == 0 }
        let result = try XCTUnwrap(next.tasks.first)
        XCTAssertEqual(result.status, .delivered, result.message)
        XCTAssertNotEqual(result.attemptID, active.attemptID)
        let file = URL(fileURLWithPath: try XCTUnwrap(result.path))
        let original = try Data(contentsOf: work.appendingPathComponent("source"))
        XCTAssertEqual(try Data(contentsOf: file), original)
        try control.fileHandleForWriting.write(contentsOf: Data("trace\n".utf8))
        let trace = work.appendingPathComponent("trace")
        try await waitFor { FileManager.default.fileExists(atPath: trace.path) }
        struct Request: Decodable {
            let method: String
            let status, start, end, sent: Int
            let ifRange: Bool?
        }
        let records = try JSONDecoder().decode([Request].self, from: Data(contentsOf: trace))
        let resumed = records.filter { $0.method == "GET" && $0.ifRange != nil }
        XCTAssertFalse(resumed.isEmpty)
        XCTAssertTrue(resumed.allSatisfy { $0.status == 206 && $0.ifRange == true && $0.sent == $0.end - $0.start })
        XCTAssertLessThanOrEqual(resumed.reduce(0) { $0 + $1.sent }, original.count - 262144)
        XCTAssertFalse(records.contains { $0.method == "GET" && $0.sent == original.count })
        let saved = try JSONDecoder().decode([[Int]].self, from: Data(contentsOf: work.appendingPathComponent("saved")))
        let coverage = (saved + resumed.map { [$0.start, $0.end] }).sorted { $0[0] < $1[0] }
        var offset = 0
        for range in coverage {
            XCTAssertEqual(range[0], offset, "Resumed ranges must neither overlap nor skip verified bytes")
            offset = range[1]
        }
        XCTAssertEqual(offset, original.count)
    }
}
