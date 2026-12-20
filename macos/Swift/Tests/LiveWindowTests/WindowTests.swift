import LiveSession
import AppKit
import XCTest
@testable import LiveWindow

final class WindowTests: XCTestCase {
    @MainActor
    func testReturnSubmitsButShiftReturnAddsLine() throws {
        let editor = LinkEditor(frame: NSRect(x: 0, y: 0, width: 300, height: 80))
        var submitted = [String]()
        editor.submit = { [weak editor] in submitted.append(editor?.string ?? "") }
        editor.insertText("分享", replacementRange: NSRange(location: 0, length: 0))
        for modifiers: NSEvent.ModifierFlags in [.shift, []] {
            let event = try XCTUnwrap(NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: modifiers,
                timestamp: 0, windowNumber: 0, context: nil, characters: "\r", charactersIgnoringModifiers: "\r",
                isARepeat: false, keyCode: 36))
            editor.keyDown(with: event)
        }
        XCTAssertEqual(submitted, ["分享\n"])
        XCTAssertEqual(editor.string, "分享\n")
    }
}

extension WindowTests {
    func testDevelopmentDirectoryNeverFallsBackOnBadInput() throws {
        let root = URL.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        XCTAssertNil(try Launcher.downloadsFolder([]))
        XCTAssertTrue(try Launcher.downloadsFolder(["--downloads-folder", root.path])?.path == root.path)
        for argument in ["", "relative", root.path + "/missing", "/dev/null"] {
            XCTAssertThrowsError(try Launcher.downloadsFolder(["--downloads-folder", argument]))
        }
    }
}

extension WindowTests {
    @MainActor
    func testQuitAllowsGoingBackAndWaitsForShutdown() {
        let quit = QuitFlow()
        var stopped: (() -> Void)?
        var exited = false
        func request(_ count: Int, _ confirmed: Bool) -> NSApplication.TerminateReply {
            quit.request(active: count, confirm: { active in
                XCTAssertEqual(active, 2)
                return confirmed
            }, stop: { stopped = $0 }, terminate: { exited = true })
        }
        XCTAssertEqual(request(2, false), .terminateCancel)
        XCTAssertNil(stopped)
        XCTAssertEqual(request(2, true), .terminateCancel)
        XCTAssertEqual(request(0, false), .terminateCancel)
        XCTAssertFalse(exited)
        stopped?()
        XCTAssertTrue(exited)
        XCTAssertEqual(request(0, false), .terminateNow)
    }
}


extension WindowTests {
    func testOnlyShowProgressForTheCurrentStage() {
        XCTAssertEqual(DownloadStatus.downloading.fraction(progress: 0.7, post: nil), 0.7)
        XCTAssertNil(DownloadStatus.processing.fraction(progress: 1, post: nil))
        XCTAssertEqual(DownloadStatus.processing.fraction(progress: 1, post: 0.25), 0.25)
        for status in [DownloadStatus.cancelling, .cancelled, .failed, .unknown, .incomplete, .delivered] {
            XCTAssertNil(status.fraction(progress: 1, post: 0.75))
        }
    }
}

extension WindowTests {
    func testCoverKeepsOnlyAThumbnailAndRejectsInvalidBytes() throws {
        XCTAssertNil(thumbnail(Data("missing".utf8)))
        let large = try XCTUnwrap(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 1408, pixelsHigh: 792,
            bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
            bytesPerRow: 0, bitsPerPixel: 0))
        let sample = try XCTUnwrap(large.representation(using: .png, properties: [:]))
        let image = try XCTUnwrap(thumbnail(sample))
        XCTAssertEqual(image.width, 352)
        XCTAssertEqual(image.height, 198)
    }
}

extension WindowTests {
    @MainActor
    func testHistoryBackRestoresPreviousPageEvenWhenSidebarIsHidden() {
        let navigation = Navigation()
        navigation.downloads = true
        navigation.showHistory()
        navigation.showHistory()
        XCTAssertTrue(navigation.history)
        XCTAssertFalse(navigation.downloads)
        navigation.leaveHistory()
        XCTAssertFalse(navigation.history)
        XCTAssertTrue(navigation.downloads)
        navigation.focusInput()
        navigation.showHistory()
        navigation.leaveHistory()
        XCTAssertFalse(navigation.history)
        XCTAssertFalse(navigation.downloads)
    }
}
