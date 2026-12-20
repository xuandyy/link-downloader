import XCTest
import UserNotifications
@testable import LiveWindow
@testable import LiveSession

final class NotificationTests: XCTestCase {
    @MainActor
    func testDeniedPermissionDoesNotRepeat() throws {
        var prompts = [@MainActor (Bool) -> Void]()
        let notifications = DownloadNotifications(authorize: { prompts.append($0) },
            background: { true }, send: { _ in XCTFail("拒绝授权后不投递") })
        XCTAssertTrue(prompts.isEmpty)
        let first = UUID(), second = UUID()
        notifications.update(first, .submitting)
        notifications.update(second, .submitting)
        notifications.update(first, .delivered)
        try XCTUnwrap(prompts.first)(false)
        notifications.update(second, .failed)
        notifications.update(UUID(), .submitting)
        XCTAssertEqual(prompts.count, 1)
    }

    @MainActor
    func testReturningBeforePermissionReplySuppressesPendingNotification() throws {
        var reply: (@MainActor (Bool) -> Void)?
        var background = true
        var requests = [UNNotificationRequest]()
        let notifications = DownloadNotifications(authorize: { reply = $0 },
            background: { background }, send: { requests.append($0) })
        let first = UUID(), second = UUID()
        notifications.update(first, .submitting)
        notifications.update(first, .delivered)
        background = false
        try XCTUnwrap(reply)(true)
        background = true
        notifications.update(second, .submitting)
        notifications.update(second, .failed)
        XCTAssertEqual(requests.map(\.identifier), [second.uuidString])
    }
}

extension NotificationTests {
    @MainActor
    func testOnlyBackgroundResultsUseAnonymousNotifications() throws {
        var prompts = [@MainActor (Bool) -> Void]()
        var requests = [UNNotificationRequest]()
        var background = false
        let notifications = DownloadNotifications(authorize: { prompts.append($0) },
            background: { background }, send: { requests.append($0) })
        let first = UUID()
        notifications.update(first, .submitting)
        notifications.update(first, .delivered)
        background = true
        let id = UUID()
        notifications.update(id, .submitting)
        notifications.update(id, .processing)
        notifications.update(id, .pausing)
        notifications.update(id, .paused)
        notifications.update(id, .cancelling)
        notifications.update(id, .cancelled)
        let results: [DownloadStatus] = [.delivered, .incomplete, .failed, .unknown]
        let ids = results.map { _ in UUID() }
        for (index, status) in results.enumerated() {
            notifications.update(ids[index], .submitting)
            notifications.update(ids[index], status)
            if index == 0 {
                XCTAssertTrue(requests.isEmpty)
                try XCTUnwrap(prompts.first)(true)
            }
        }
        XCTAssertEqual(requests.map(\.identifier), ids.map(\.uuidString))
        XCTAssertEqual(requests.map(\.content.title), ["下载完成", "下载内容不完整", "下载失败", "下载结果待核对"])
        for request in requests {
            XCTAssertTrue(request.content.userInfo.isEmpty)
            XCTAssertTrue(request.content.attachments.isEmpty)
            XCTAssertTrue(request.content.subtitle.isEmpty)
            XCTAssertEqual(request.content.body, "点击查看下载任务。")
        }
        background = false
        notifications.update(UUID(), .failed)
        XCTAssertEqual(requests.count, 4)
    }
}

extension NotificationTests {
    @MainActor
    func testNotificationOpensOnlyMatchingTask() {
        let folder = URL.temporaryDirectory
        let session = WindowSession(root: folder, directory: folder)
        func download() -> DownloadTask {
            DownloadTask(cardID: UUID(), title: "私人标题", formatID: "v", label: "视频",
                         directory: folder, directoryIdentity: DirectoryIdentity(device: 1, inode: 1),
                         status: .delivered, path: folder.appendingPathComponent("私人文件.mp4").path)
        }
        let target = download()
        session.tasks = [download(), target]
        let navigation = Navigation()
        var shown = 0
        let identifier = target.id.uuidString
        navigation.openNotification(identifier, in: session) { shown += 1 }
        XCTAssertTrue(navigation.downloads)
        XCTAssertEqual(navigation.selectedTask, target.id)
        XCTAssertEqual(shown, 1)
        XCTAssertTrue(session.notice.isEmpty)
        XCTAssertEqual(session.tasks.count, 2)

        let restarted = WindowSession(root: folder, directory: folder)
        restarted.tasks = [download()]
        let next = Navigation()
        next.openNotification(identifier, in: restarted) { shown += 1 }
        XCTAssertNil(next.selectedTask)
        XCTAssertFalse(next.downloads)
        XCTAssertEqual(shown, 1)
    }
}
