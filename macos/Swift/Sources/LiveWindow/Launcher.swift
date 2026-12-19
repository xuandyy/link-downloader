import SwiftUI
import LiveSession

@main
enum Launcher {
    enum InvalidArguments: Error { case downloads }

    // 本机走查可用临时目录替代系统 Downloads。输错参数必须在启动会话前停止。
    static func downloadsFolder(_ arguments: [String]) throws -> URL? {
        if arguments.isEmpty { return nil }
        var directory: ObjCBool = false
        guard arguments.count == 2, arguments[0] == "--downloads-folder", arguments[1].hasPrefix("/"),
              FileManager.default.fileExists(atPath: arguments[1], isDirectory: &directory),
              directory.boolValue else { throw InvalidArguments.downloads }
        return URL(fileURLWithPath: arguments[1], isDirectory: true)
    }

    @MainActor
    static func main() {
        let downloads: URL?
        do { downloads = try downloadsFolder(Array(CommandLine.arguments.dropFirst())) }
        catch {
            fputs("可选参数 --downloads-folder 需要已存在目录的绝对路径。\n", stderr)
            exit(64)
        }
        let app = NSApplication.shared
        app.setActivationPolicy(.regular)
        let session = WindowSession(root: URL.currentDirectory(), downloadsFolder: downloads)
        let delegate = WindowDelegate(session: session)
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }
}

@MainActor
final class QuitFlow {
    private enum State { case running, stopping, stopped }
    private var state = State.running

    func request(active: Int, confirm: (Int) -> Bool, stop: (@escaping () -> Void) -> Void,
                 terminate: @escaping () -> Void) -> NSApplication.TerminateReply {
        if state == .stopped { return .terminateNow }
        guard state == .running, active == 0 || confirm(active) else { return .terminateCancel }
        // 保持主运行循环畅通，等后台客户端真正退出后再发起最终退出。
        state = .stopping
        stop {
            self.state = .stopped
            terminate()
        }
        return .terminateCancel
    }
}

@MainActor
final class Navigation: ObservableObject {
    @Published var downloads = false
    @Published var selectedTask: UUID?
    weak var editor: LinkEditor?

    func focusInput() {
        downloads = false
        editor?.window?.makeFirstResponder(editor)
        editor?.selectAll(nil)
    }
}

@MainActor
final class WindowDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let session: WindowSession
    let navigation = Navigation()
    let quit = QuitFlow()
    let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1120, height: 760),
                          styleMask: [.titled, .closable, .resizable, .miniaturizable],
                          backing: .buffered, defer: false)

    init(session: WindowSession) { self.session = session }

    func applicationDidFinishLaunching(_ notification: Notification) {
        window.title = "链接解析下载器"
        window.isReleasedWhenClosed = false
        window.isRestorable = false
        window.delegate = self
        window.contentView = NSHostingView(rootView: WindowView(session: session, navigation: navigation))
        window.contentMinSize = NSSize(width: 925, height: 580)
        window.center()
        installMenus()
        show()
        session.start()
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        sender.orderOut(nil)
        return false
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        show()
        return false
    }

    @objc func show() {
        if window.isMiniaturized { window.deminiaturize(nil) }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        quit.request(active: session.activeCount, confirm: confirmQuit, stop: { finished in
            window.ignoresMouseEvents = true
            window.title = "正在停止并退出…"
            session.shutdown(finished)
        }, terminate: { DispatchQueue.main.async { sender.terminate(nil) } })
    }

    private func confirmQuit(_ count: Int) -> Bool {
        show()
        let alert = NSAlert()
        alert.messageText = "还有 \(count) 个下载任务未完成，要停止并退出吗？"
        alert.informativeText = "退出后无法自动恢复这些任务。只关闭窗口，下载会在后台继续。"
        alert.addButton(withTitle: "返回").keyEquivalent = "\r"
        alert.addButton(withTitle: "停止并退出").hasDestructiveAction = true
        return alert.runModal() == .alertSecondButtonReturn
    }

    @objc func focusInput() {
        show()
        navigation.focusInput()
    }

    @objc func showDownloads() {
        show()
        navigation.downloads = true
    }

    private func installMenus() {
        let bar = NSMenu()
        func menu(_ title: String) -> NSMenu {
            let item = NSMenuItem()
            bar.addItem(item)
            let menu = NSMenu(title: title)
            item.submenu = menu
            return menu
        }
        let app = menu(window.title)
        app.addItem(withTitle: "隐藏链接解析下载器", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(.separator())
        app.addItem(withTitle: "退出链接解析下载器", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")

        let edit = menu("编辑")
        edit.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")

        let view = menu("显示")
        view.addItem(withTitle: "解析新链接", action: #selector(focusInput), keyEquivalent: "l").target = self
        view.addItem(withTitle: "下载", action: #selector(showDownloads), keyEquivalent: "j").target = self

        let windows = menu("窗口")
        windows.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        windows.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windows.addItem(withTitle: "缩放", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        windows.addItem(.separator())
        windows.addItem(withTitle: window.title, action: #selector(show), keyEquivalent: "1").target = self
        NSApp.mainMenu = bar
    }
}
