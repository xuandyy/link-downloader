import SwiftUI
import LiveSession

@main
enum Launcher {
    static func runtimeRoot(bundleURL: URL, executable: String) throws -> URL {
        guard bundleURL.pathExtension.lowercased() == "app" else {
            guard executable == "live-window" else { throw MissingResource(name: "应用包") }
            return URL.currentDirectory()
        }
        let root = bundleURL.resolvingSymlinksInPath().appendingPathComponent("Contents/Resources/Runtime")
        let manifest = root.deletingLastPathComponent().appendingPathComponent("RuntimeFiles.json")
        guard let data = try? Data(contentsOf: manifest),
              let paths = try? JSONDecoder().decode([String].self, from: data), !paths.isEmpty else {
            throw MissingResource(name: "运行资源清单")
        }
        let files = FileManager.default
        let executables = [".venv-macos/bin/python", "ffmpeg/ffmpeg", "ffmpeg/ffprobe"]
        for path in executables + paths {
            let file = root.appendingPathComponent(path, isDirectory: false)
            var directory: ObjCBool = false
            guard file.resolvingSymlinksInPath().path.hasPrefix(root.path + "/"),
                  files.fileExists(atPath: file.path, isDirectory: &directory), !directory.boolValue,
                  files.isReadableFile(atPath: file.path),
                  !executables.contains(path) || files.isExecutableFile(atPath: file.path) else {
                throw MissingResource(name: "运行文件（\(file.lastPathComponent)）")
            }
        }
        return root
    }

    struct MissingResource: LocalizedError {
        let name: String
        var errorDescription: String? { "应用内的\(name)缺失或不可用。请重新构建，或换用完整的应用副本。" }
    }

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
        let root: URL
        let folders: LaunchFolders
        do {
            root = try runtimeRoot(bundleURL: Bundle.main.bundleURL,
                                   executable: Bundle.main.executableURL?.lastPathComponent ?? "")
            folders = try LaunchFolders(bundleID: Bundle.main.bundleIdentifier, downloads: downloads)
        } catch {
            let alert = NSAlert()
            alert.alertStyle = .critical
            alert.messageText = "无法启动链接解析下载器"
            alert.informativeText = error.localizedDescription
            alert.addButton(withTitle: "退出")
            app.activate(ignoringOtherApps: true)
            alert.runModal()
            exit(1)
        }
        let session = WindowSession(root: root, downloadsFolder: folders.downloads,
                                    library: folders.library, allowLoopbackSamples: folders.samples)
        let delegate = WindowDelegate(session: session, systemNotifications: folders.systemNotifications)
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }
}

@MainActor
final class QuitFlow {
    private enum State { case running, stopping, stopped }
    private var state = State.running

    func abort() { state = .running }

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
    @Published private(set) var history = false
    private var fromDownloads = false
    @Published var downloads = false {
        didSet { history = false }
    }
    @Published var settings = false
    @Published var selectedTask: UUID?
    weak var editor: LinkEditor?

    func showHistory() {
        guard !history else { return }
        fromDownloads = downloads
        downloads = false
        history = true
    }

    func leaveHistory() {
        guard history else { return }
        downloads = fromDownloads
    }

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

    let systemNotifications: Bool

    init(session: WindowSession, systemNotifications: Bool) {
        self.session = session
        self.systemNotifications = systemNotifications
    }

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
        if session.disconnected, session.shutdownIssue != nil {
            let alert = NSAlert()
            alert.messageText = "保存结果未确认，仍要退出吗？"
            alert.informativeText = "建议返回并重启引擎，先核对未完成任务。"
            alert.addButton(withTitle: "返回")
            alert.addButton(withTitle: "仍要退出")
            return alert.runModal() == .alertSecondButtonReturn ? .terminateNow : .terminateCancel
        }
        return quit.request(active: session.activeCount, confirm: confirmQuit, stop: { finished in
            window.ignoresMouseEvents = true
            window.title = "正在停止并退出…"
            session.shutdown { [weak self] in
                guard let self, let issue = self.session.shutdownIssue else { finished(); return }
                self.quit.abort()
                self.window.ignoresMouseEvents = false
                self.window.title = "链接解析下载器"
                self.showDownloads()
                DispatchQueue.main.async {
                    let alert = NSAlert()
                    alert.messageText = "未能确认任务已保存"
                    alert.informativeText = issue
                    alert.addButton(withTitle: "返回窗口")
                    if self.session.ready { alert.addButton(withTitle: "重试保存并退出") }
                    alert.beginSheetModal(for: self.window) { response in
                        if response == .alertSecondButtonReturn { sender.terminate(nil) }
                    }
                }
            }
        }, terminate: { DispatchQueue.main.async { sender.terminate(nil) } })
    }

    private func confirmQuit(_ count: Int) -> Bool {
        show()
        let alert = NSAlert()
        alert.messageText = "还有 \(count) 个下载任务未完成，要暂停并退出吗？"
        alert.informativeText = "下次打开后需手动继续。部分来源可能需要重新下载。只关闭窗口，下载会在后台继续。"
        alert.addButton(withTitle: "返回").keyEquivalent = "\r"
        alert.addButton(withTitle: "暂停并退出")
        return alert.runModal() == .alertSecondButtonReturn
    }

    @objc func focusInput() {
        show()
        navigation.focusInput()
    }

    @objc func showSettings() {
        show()
        navigation.settings = true
    }

    @objc func showHistory() {
        show()
        navigation.showHistory()
    }

    @objc func showDownloads() {
        show()
        navigation.downloads = true
    }

    static var credits: NSAttributedString {
        let style = NSMutableParagraphStyle()
        style.alignment = .center
        style.lineSpacing = 3
        let credits = NSMutableAttributedString(
            string: "个人 Mac 适配 · xuandyy\n原作者 · MoyerZhang-Claude\n",
            attributes: [.foregroundColor: NSColor.labelColor, .paragraphStyle: style])
        let source = URL(string: "https://github.com/MoyerZhang-Claude/link-downloader")!
        credits.append(NSAttributedString(string: "上游开源项目（GPL-3.0）",
                                          attributes: [.link: source, .paragraphStyle: style]))
        return credits
    }

    @objc func showAbout() {
        NSApp.orderFrontStandardAboutPanel(options: [.applicationName: "链接解析下载器", .credits: Self.credits])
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
        app.addItem(withTitle: "关于链接解析下载器", action: #selector(showAbout), keyEquivalent: "").target = self
        app.addItem(.separator())
        app.addItem(withTitle: "设置…", action: #selector(showSettings), keyEquivalent: ",").target = self
        app.addItem(.separator())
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

        view.addItem(withTitle: "历史", action: #selector(showHistory), keyEquivalent: "y").target = self

        let windows = menu("窗口")
        windows.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        windows.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windows.addItem(withTitle: "缩放", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        windows.addItem(.separator())
        windows.addItem(withTitle: window.title, action: #selector(show), keyEquivalent: "1").target = self
        NSApp.mainMenu = bar
    }
}
