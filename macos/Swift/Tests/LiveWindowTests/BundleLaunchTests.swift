import AppKit
import XCTest
@testable import LiveWindow

final class BundleLaunchTests: XCTestCase {
    @MainActor
    func testAboutCreditsAdaptationAndUpstream() {
        let credits = WindowDelegate.credits
        XCTAssertTrue(credits.string.contains("个人 Mac 适配"))
        XCTAssertTrue(credits.string.contains("MoyerZhang-Claude"))
        var links = [URL]()
        credits.enumerateAttribute(.link, in: NSRange(location: 0, length: credits.length)) { value, _, _ in
            if let link = value as? URL { links.append(link) }
        }
        XCTAssertTrue(links.contains { $0.absoluteString == "https://github.com/MoyerZhang-Claude/link-downloader" })
    }

    func testMissingRuntimeNeverUsesWorkingDirectory() throws {
        let bundle = URL.temporaryDirectory.appendingPathComponent("移出开发目录 \(UUID()).app")
        XCTAssertThrowsError(try Launcher.runtimeRoot(bundleURL: bundle, executable: "LinkDownloader"))
        let directory = URL.currentDirectory()
        XCTAssertThrowsError(try Launcher.runtimeRoot(bundleURL: directory, executable: "LinkDownloader"))
        XCTAssertEqual(try Launcher.runtimeRoot(bundleURL: directory, executable: "live-window"), directory)
    }

    func testMovedBundleRequiresItsOwnToolsAndModules() throws {
        let manager = FileManager.default
        let parent = URL.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? manager.removeItem(at: parent) }
        let bundle = parent.appendingPathComponent("中文 空格.app")
        let root = bundle.appendingPathComponent("Contents/Resources/Runtime")
        let required = [".venv-macos/bin/python", "ffmpeg/ffmpeg", "ffmpeg/ffprobe", "macos/engine/media_engine.py"]
        for path in required {
            let file = root.appendingPathComponent(path)
            try manager.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data("fixture".utf8).write(to: file)
            try manager.setAttributes([.posixPermissions: 0o755], ofItemAtPath: file.path)
        }
        try JSONEncoder().encode(required).write(to: root.deletingLastPathComponent()
            .appendingPathComponent("RuntimeFiles.json"))
        let selected = try Launcher.runtimeRoot(bundleURL: bundle, executable: "LinkDownloader")
        XCTAssertEqual(selected.path, root.resolvingSymlinksInPath().path)
        let tool = root.appendingPathComponent("ffmpeg/ffmpeg")
        try manager.setAttributes([.posixPermissions: 0o644], ofItemAtPath: tool.path)
        XCTAssertThrowsError(try Launcher.runtimeRoot(bundleURL: bundle, executable: "LinkDownloader"))
        try manager.setAttributes([.posixPermissions: 0o755], ofItemAtPath: tool.path)
        for path in ["ffmpeg/ffprobe", "macos/engine/media_engine.py", ".venv-macos/bin/python"] {
            let file = root.appendingPathComponent(path)
            let outside = parent.appendingPathComponent("outside")
            try manager.moveItem(at: file, to: outside)
            XCTAssertThrowsError(try Launcher.runtimeRoot(bundleURL: bundle, executable: "LinkDownloader")) { error in
                XCTAssertTrue(error.localizedDescription.contains(file.lastPathComponent))
            }
            try manager.createSymbolicLink(at: file, withDestinationURL: outside)
            XCTAssertThrowsError(try Launcher.runtimeRoot(bundleURL: bundle, executable: "LinkDownloader"))
            try manager.removeItem(at: file)
            try manager.moveItem(at: outside, to: file)
        }
    }
}

extension BundleLaunchTests {
    func testPrivateRootsStaySeparateAcrossLaunches() throws {
        let temp = URL.temporaryDirectory.resolvingSymlinksInPath().appendingPathComponent(UUID().uuidString)
        let files = FileManager.default
        try files.createDirectory(at: temp, withIntermediateDirectories: false)
        defer { try? files.removeItem(at: temp) }
        let app = "io.github.xuandyy.LinkDownloader"
        func launch(_ id: String?, _ folder: URL? = nil) throws -> LaunchFolders {
            try LaunchFolders(bundleID: id, downloads: folder, temporary: temp, support: temp)
        }
        let normal = try launch(app)
        XCTAssertNil(normal.downloads)
        XCTAssertFalse(normal.samples)
        XCTAssertTrue(normal.systemNotifications)
        XCTAssertFalse(try launch(app, temp).systemNotifications)
        XCTAssertEqual(normal.library.lastPathComponent, app)
        let testID = app + ".acceptance.SAMPLE"
        func personalSupport() -> URL {
            XCTFail("Acceptance must not consult the normal application support directory")
            return temp
        }
        let test = try LaunchFolders(bundleID: testID, downloads: nil, temporary: temp, support: personalSupport())
        XCTAssertFalse(test.systemNotifications)
        XCTAssertFalse(try launch(nil).systemNotifications)
        XCTAssertEqual(test.library, try launch(testID).library)
        XCTAssertNotEqual(test.library, normal.library)
        XCTAssertTrue(test.samples)
        XCTAssertTrue(try XCTUnwrap(test.downloads).path.hasPrefix(temp.path + "/"))
        XCTAssertFalse(files.fileExists(atPath: test.library.path))
        XCTAssertNotEqual(try launch(nil).library, try launch(nil).library)
        XCTAssertTrue(try launch(nil, temp).samples)
        XCTAssertEqual(try launch(nil, temp).library, try launch(nil, temp).library)
        XCTAssertThrowsError(try launch("../.acceptance.foo"))
        let aliasID = testID + "Alias"
        try files.createSymbolicLink(at: temp.appendingPathComponent(aliasID + ".downloads"),
                                     withDestinationURL: temp)
        XCTAssertThrowsError(try launch(aliasID))
    }
}
