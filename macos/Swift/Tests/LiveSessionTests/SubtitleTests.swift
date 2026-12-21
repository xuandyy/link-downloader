import XCTest
@testable import LiveSession

extension WindowIntegrationTests {
    @MainActor
    func testSubtitleChoiceIsFrozenAndHistoryChecksTheFile() async throws {
        let session = try await launch(persistent: true)
        let card = try await parse("captions.html", in: session)
        XCTAssertTrue(session.supportsSubtitles)
        XCTAssertFalse(session.saveSubtitles)
        session.saveSubtitles = true
        session.download(card)
        session.saveSubtitles = false
        try await waitFor { session.activeCount == 0 }
        let job = try XCTUnwrap(session.tasks.first)
        XCTAssertEqual(job.status, .delivered, job.message)
        let track = try XCTUnwrap(job.subtitleResults.first)
        let video = URL(fileURLWithPath: try XCTUnwrap(job.path))
        let file = video.deletingPathExtension().appendingPathExtension("zh.srt")
        XCTAssertEqual(track.path, file.path)
        XCTAssertEqual(try String(contentsOf: file, encoding: .utf8), "1\n00:00:00,150 --> 00:00:00,900\n你好\n\n")
        await withCheckedContinuation { continuation in session.shutdown { continuation.resume() } }
        let next = try await connect(persistent: true)
        next.refreshHistory()
        try await waitFor { !next.historyBusy }
        let row = try XCTUnwrap(next.history.first)
        let saved = try XCTUnwrap(row.subtitleResults.first)
        var shown: URL?
        next.presentFile = { url, reveal in if reveal { shown = url }; return true }
        next.revealSubtitle(saved, for: row)
        try await waitFor { shown != nil }
        XCTAssertEqual(shown?.path, file.path)
        shown = nil
        var revealed = Set<URL>()
        next.presentFile = { url, reveal in if reveal { revealed.insert(url) }; return true }
        next.open(row, reveal: true)
        next.revealSubtitle(saved, for: row)
        try await waitFor { next.checkingFiles.isEmpty }
        XCTAssertEqual(revealed, [file, video])
        next.presentFile = { url, reveal in if reveal { shown = url }; return true }
        try Data("edited".utf8).write(to: file, options: .atomic)
        next.revealSubtitle(saved, for: row)
        XCTAssertNil(shown)
        XCTAssertTrue(next.notice.contains("替换"))
        next.open(row, reveal: true)
        next.clearHistory()
        try await waitFor { !next.historyBusy }
        XCTAssertNil(shown)
        XCTAssertEqual(try Data(contentsOf: file), Data("edited".utf8))
        XCTAssertTrue(FileManager.default.fileExists(atPath: video.path))
    }
}
