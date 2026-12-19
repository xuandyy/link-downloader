import AppKit
import MediaClient
import UniformTypeIdentifiers

struct FileIdentity: Equatable {
    let device: dev_t
    let inode: ino_t
    let size: off_t
    let modified: Date

    init?(_ url: URL) {
        var info = stat()
        guard lstat(url.path, &info) == 0, info.st_mode & S_IFMT == S_IFREG else { return nil }
        device = info.st_dev
        inode = info.st_ino
        size = info.st_size
        modified = Date(timeIntervalSince1970: Double(info.st_mtimespec.tv_sec)
                        + Double(info.st_mtimespec.tv_nsec) / 1e9)
    }
}

extension WindowSession {
    func prepare(_ url: URL) -> Bool {
        if defaultFolder == url {
            try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: false)
        }
        var info = stat()
        guard url.isFileURL, lstat(url.path, &info) == 0, info.st_mode & S_IFMT == S_IFDIR,
              access(url.path, W_OK | X_OK) == 0 else {
            notice = "保存目录不可用，请检查权限或另选可写目录。"
            return false
        }
        defaultFolder = nil
        return true
    }

    public func openDirectory() {
        if prepare(directory), !NSWorkspace.shared.open(directory) {
            notice = "无法打开保存目录，请检查路径和访问权限。"
        }
    }

    public func open(_ task: DownloadTask, reveal: Bool = false) {
        guard let path = task.path, let receipt = task.receipt else {
            notice = "无法确认成品位置，请检查保存目录。"
            return
        }
        let file = URL(fileURLWithPath: path)
        guard FileIdentity(file) == receipt else {
            notice = "成品已移动、被替换或不可访问，请检查保存目录。"
            return
        }
        if reveal {
            NSWorkspace.shared.activateFileViewerSelecting([file])
        } else if let type = UTType(filenameExtension: file.pathExtension),
                  type.conforms(to: .audiovisualContent), NSWorkspace.shared.open(file) {
            notice = "已请求打开成品。"
        } else {
            notice = "无法直接播放，请在 Finder 中显示并选择播放器。"
        }
    }

    public func canDownload(_ card: ResultCard) -> Bool {
        ready && !card.expired && cards.contains(where: { $0.id == card.id })
    }

    public func download(_ card: ResultCard) {
        guard canDownload(card), prepare(directory) else { return }
        submit(card, to: directory)
    }

    func submit(_ card: ResultCard, to folder: URL) {
        let id = nextID()
        guard let format = card.item.formats.first(where: { $0.formatId == card.formatID }),
              let selection = card.item.select(formatId: card.formatID),
              send(try? selection.downloadRequest(id: id, directory: folder)) else {
            notice = "未能提交，请重新解析后再试。"
            return
        }
        let task = DownloadTask(cardID: card.id, title: card.item.title, formatID: card.formatID,
                                label: format.label, directory: folder)
        tasks.insert(task, at: 0)
        requestIDToTask[id] = task.id
    }

    func receiveDownload(_ data: Data) {
        guard let event = try? JSONDecoder().decode(DownloadEvent.self, from: data) else { return }
        switch event {
        case let .accepted(id, taskID):
            guard let key = requestIDToTask.removeValue(forKey: id),
                  let i = tasks.firstIndex(where: { $0.id == key }) else { return }
            engineTasks[taskID] = key
            tasks[i].status = .accepted
        case let .rejected(id, code):
            rejected(id, code)
        case let .missingTool(id, _):
            rejected(id, "missing_tool")
        case let .progress(taskID, progress, post, eta):
            guard let i = index(taskID) else { return }
            tasks[i].progress = progress
            tasks[i].post = post
            tasks[i].postETA = eta
            tasks[i].status = progress >= 1 || post != nil ? .processing : .downloading
        case let .delivered(taskID, path), let .deliveredWithGaps(taskID, path, _, _):
            guard let i = index(taskID) else { return }
            engineTasks.removeValue(forKey: taskID)
            let file = URL(fileURLWithPath: path)
            tasks[i].status = .delivered
            tasks[i].path = path
            if file.deletingLastPathComponent().path == tasks[i].directory.path {
                tasks[i].receipt = FileIdentity(file)
            }
        case let .failed(taskID, code), let .cancelled(taskID, code):
            guard let i = index(taskID) else { return }
            engineTasks.removeValue(forKey: taskID)
            if case .cancelled = event { tasks[i].status = .cancelled }
            else { tasks[i].status = .failed }
            if let code { tasks[i].message = advice(code) }
        }
    }

    private func index(_ taskID: String) -> Int? {
        guard let key = engineTasks[taskID] else { return nil }
        return tasks.firstIndex { $0.id == key }
    }

    private func rejected(_ id: Int, _ code: String) {
        guard let key = requestIDToTask.removeValue(forKey: id),
              let i = tasks.firstIndex(where: { $0.id == key }) else { return }
        tasks[i].status = .failed
        tasks[i].message = "未受理。" + advice(code)
    }

    func advice(_ code: String) -> String {
        switch code {
        case "missing_tool": return "缺少媒体工具，请检查 FFmpeg 和 ffprobe。"
        case "unsafe_destination": return "保存目录不可用，请另选可写目录。"
        case "cross_device": return "无法安全跨卷交付，请选择本机同卷目录。"
        case "insufficient_space": return "磁盘空间不足，请检查临时卷和目标卷。"
        case "busy": return "引擎忙，请稍后重试。"
        default: return "操作失败，请检查链接和保存目录。"
        }
    }
}
