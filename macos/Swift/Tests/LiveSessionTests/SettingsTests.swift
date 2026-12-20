import XCTest
import LiveSession

extension WindowSessionTests {
    @MainActor
    func testUnavailableLibraryNeverBecomesReady() async throws {
        let old = try await session("raise AssertionError()", persistent: true,
                                    startupFailure: true, capability: false)
        XCTAssertFalse(old.ready)
        XCTAssertTrue(old.notice.contains("版本"))
        let held = try await session("""
        assert method == 'openLibrary' and not p
        assert sys.argv[1:] == ['--library', str(pathlib.Path.cwd() / 'library'), '--allow-loopback-samples', '--private-channel'] or (
            sys.argv[1] == '--library' and pathlib.Path(sys.argv[2]).resolve() == pathlib.Path.cwd() / 'library'
            and sys.argv[3:] == ['--allow-loopback-samples', '--private-channel'])
        send(id=id, error=dict(code='library_busy'))
        """, persistent: true, startupFailure: true)
        XCTAssertFalse(held.ready)
        XCTAssertTrue(held.notice.contains("实例"))
    }

    @MainActor
    func testConfirmedDirectorySurvivesRestartAndRejectsReplacement() async throws {
        let s = try await session("""
        store = pathlib.Path('prefs')
        if method == 'openLibrary':
            send(id=id, result=json.loads(store.read_text()) if store.exists() else dict(version=1, naming='quality'))
        elif method == 'settings':
            if 'directory' in p:
                st = os.stat(p['directory'])
                assert p['directoryDevice'] == str(st.st_dev) and p['directoryInode'] == str(st.st_ino)
            p['version'] += 1
            store.write_text(json.dumps(p))
            send(id=id, result=p)
        elif method == 'download':
            send(id=id, result=dict(taskId=tid, jobId='j'+tid, version=1))
            send(event='task', taskId=tid, status='cancelled', jobId='j'+tid, version=2)
        """, persistent: true)
        let initial = s.directory
        let folder = initial.deletingLastPathComponent().appendingPathComponent("中文", isDirectory: true)
        let files = FileManager.default
        try files.createDirectory(at: folder, withIntermediateDirectories: false)
        s.changeDirectory(folder)
        XCTAssertEqual(s.directory, initial)
        try await waitFor { s.directory.path == folder.path }
        await withCheckedContinuation { done in s.shutdown { done.resume() } }
        try files.moveItem(at: folder, to: folder.appendingPathExtension("old"))
        try files.createDirectory(at: folder, withIntermediateDirectories: false)
        s.start()
        try await waitFor { s.ready }
        XCTAssertEqual(s.directory.path, folder.path)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        let first = try XCTUnwrap(s.cards.first)
        s.download(first)
        XCTAssertTrue(s.tasks.isEmpty)
        XCTAssertTrue(s.notice.contains("替换"))
        s.changeDirectory(folder)
        try await waitFor { !s.savingSettings }
        s.download(first)
        try await waitFor { s.tasks.first?.status == .cancelled }
        s.resetDirectory()
        try await waitFor { s.directory == initial }
        XCTAssertEqual(s.tasks.first?.directory.path, folder.path)
    }
}

extension WindowSessionTests {
    @MainActor
    func testSettingsWriteFailureKeepsOriginalAndStaleRefreshIsExplicit() async throws {
        let s = try await session("""
        if method == 'openLibrary' or not p:
            send(id=id, result=dict(version=number, naming='quality'))
        else:
            send(id=id, error=dict(code='library_write' if number == 2 else 'stale_version'))
        """, persistent: true)
        let original = s.directory
        s.changeDirectory(original.deletingLastPathComponent())
        try await waitFor { !s.savingSettings }
        XCTAssertEqual(s.directory, original)
        XCTAssertTrue(s.settingsMessage.contains("未能保存"))
        s.changeDirectory(original.deletingLastPathComponent())
        try await waitFor { !s.savingSettings }
        XCTAssertEqual(s.directory, original)
        XCTAssertTrue(s.settingsMessage.contains("重新读取"))
    }
}

extension WindowSessionTests {
    @MainActor
    func testTemplatePreviewAndValidatedSingleNameDoNotAffectBatch() async throws {
        let s = try await session("""
        if method == 'openLibrary':
            send(id=id, result=dict(version=1, naming='quality'))
        elif method == 'settings':
            assert p['naming'] == 'title'
            send(id=id, result=dict(version=2, naming='title'))
        elif method == 'download':
            assert p.get('basename') == ('作品' if p['resultId'].endswith('-0') else None)
            send(id=id, result=dict(taskId=tid, jobId='j'+tid, version=1))
            send(event='task', taskId=tid, status='cancelled', jobId='j'+tid, version=2)
        """, persistent: true)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        let first = try XCTUnwrap(s.cards.first)
        XCTAssertEqual(s.basename(first), "Demo [v]")
        s.useQualityInName(false)
        try await waitFor { !s.savingSettings }
        XCTAssertEqual(s.basename(first), "Demo")
        for invalid in ["", "   ", ".hidden", "..", "a/b", "a:b", "a\\b", "a\nb", String(repeating: "中", count: 67)] {
            s.rename(first, to: invalid)
            XCTAssertFalse(s.canDownload(try XCTUnwrap(s.cards.first)))
        }
        s.rename(first, to: " 作品 ")
        s.download(try XCTUnwrap(s.cards.first))
        s.rename(try XCTUnwrap(s.cards.last), to: "仅单项")
        s.downloadAll()
        try await waitFor { s.activeCount == 0 }
        XCTAssertEqual(s.tasks.map(\.status), [.cancelled, .cancelled])
    }
}
