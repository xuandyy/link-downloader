import AppKit
import LiveSession
import UserNotifications

@MainActor
final class DownloadNotifications {
    typealias Authorization = (@escaping @MainActor (Bool) -> Void) -> Void

    private let authorize: Authorization
    private let background: () -> Bool
    private let send: (UNNotificationRequest) -> Void

    init(authorize: @escaping Authorization, background: @escaping () -> Bool,
         send: @escaping (UNNotificationRequest) -> Void) {
        self.authorize = authorize
        self.background = background
        self.send = send
    }

    // 极短的下载可能先于授权回复完成。只暂存匿名通知，下载无需等回复。
    private enum Permission { case idle, waiting, denied, granted }
    private var permission = Permission.idle
    private var pending = [UNNotificationRequest]()

    func update(_ id: UUID, _ status: DownloadStatus) {
        if status == .submitting, permission == .idle {
            permission = .waiting
            authorize { [weak self] allowed in
                guard let self else { return }
                permission = allowed ? .granted : .denied
                if allowed && background() { pending.forEach(send) }
                pending.removeAll()
            }
            return
        }
        guard permission == .waiting || permission == .granted, background() else { return }
        let content = UNMutableNotificationContent()
        switch status {
        case .delivered: content.title = "下载完成"
        case .incomplete: content.title = "下载内容不完整"
        case .failed: content.title = "下载失败"
        case .unknown: content.title = "下载结果待核对"
        default: return
        }
        content.body = "点击查看下载任务。"
        let request = UNNotificationRequest(identifier: id.uuidString, content: content, trigger: nil)
        if permission == .waiting { pending.append(request) }
        else { send(request) }
    }
}

extension Navigation {
    func openNotification(_ identifier: String, in session: WindowSession, show: () -> Void) {
        // 仅匹配窗口会话中的尝试编号。重启后不能按相同标题或引擎编号猜测。
        guard let id = UUID(uuidString: identifier), session.tasks.contains(where: { $0.id == id }) else { return }
        downloads = true
        selectedTask = id
        show()
    }
}

extension WindowDelegate: UNUserNotificationCenterDelegate {
    private var inBackground: Bool {
        !NSApp.isActive || !window.isVisible || window.isMiniaturized
    }

    func applicationWillFinishLaunching(_ notification: Notification) {
        // 开发窗口及没有正式身份的副本不接触系统通知中心。
        guard Bundle.main.bundleIdentifier == "io.github.xuandyy.LinkDownloader" else { return }
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        let notifications = DownloadNotifications(authorize: { answer in
            Task {
                switch await center.notificationSettings().authorizationStatus {
                case .notDetermined:
                    answer((try? await center.requestAuthorization(options: .alert)) == true)
                case .authorized, .provisional: answer(true)
                default: answer(false)
                }
            }
        }, background: { [weak self] in self?.inBackground == true },
           send: { center.add($0, withCompletionHandler: nil) })
        session.onDownloadStatus = notifications.update
    }

    // 关窗或最小化时应用仍可能处于激活状态。实际展示前再检查一次。
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
                                            willPresent notification: UNNotification) async
        -> UNNotificationPresentationOptions {
        await inBackground ? [.banner, .list] : []
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
                                            didReceive response: UNNotificationResponse) async {
        guard response.actionIdentifier == UNNotificationDefaultActionIdentifier else { return }
        let identifier = response.notification.request.identifier
        await MainActor.run { navigation.openNotification(identifier, in: session, show: show) }
    }
}
