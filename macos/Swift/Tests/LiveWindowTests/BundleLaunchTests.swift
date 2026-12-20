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
