import AppKit
import CryptoKit
import MediaClient
import UniformTypeIdentifiers

struct FileIdentity: Equatable, Decodable {
    let device: dev_t
    let inode: ino_t
    let size: off_t
    let modified, changed: Int64

    init?(_ url: URL) {
        var info = stat()
        guard lstat(url.path, &info) == 0 else { return nil }
        self.init(info)
    }

    private init?(_ info: stat) {
        guard info.st_mode & S_IFMT == S_IFREG, info.st_nlink == 1 else { return nil }
        device = info.st_dev
        inode = info.st_ino
        size = info.st_size
        modified = Int64(info.st_mtimespec.tv_sec) * 1_000_000_000 + Int64(info.st_mtimespec.tv_nsec)
        changed = Int64(info.st_ctimespec.tv_sec) * 1_000_000_000 + Int64(info.st_ctimespec.tv_nsec)
    }

    func sameObject(as other: FileIdentity) -> Bool {
        device == other.device && inode == other.inode && size == other.size && modified == other.modified
    }

    // Opening a file may set a last-used xattr. A ctime change can also mean
    // an in-place edit with a restored mtime, so require the publication hash.
    func matchesContents(of file: URL, expected: Data) -> Bool {
        let fd = Darwin.open(file.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard fd >= 0 else { return false }
        defer { Darwin.close(fd) }
        var info = stat()
        guard fstat(fd, &info) == 0, FileIdentity(info) == self else { return false }
        var hash = SHA256()
        var remaining = size
        var buffer = [UInt8](repeating: 0, count: 1024 * 1024)
        while remaining > 0 {
            if Task.isCancelled { return false }
            let length = min(buffer.count, Int(remaining))
            let count = Darwin.read(fd, &buffer, length)
            if count < 0 && errno == EINTR { continue }
            guard count > 0 else { return false }
            buffer.withUnsafeBytes { hash.update(bufferPointer: UnsafeRawBufferPointer(rebasing: $0[..<count])) }
            remaining -= Int64(count)
        }
        return fstat(fd, &info) == 0 && FileIdentity(info) == self && Data(hash.finalize()) == expected
    }
}

private struct Metrics: Decodable {
    var sha256: Data?
    var downloaded, total: Int64?
    var speed, eta: Double?
    var stage, code, detail: String?
    var subtitles: Bool?
    var subtitleResults: [SubtitleResult]?
    var identity: FileIdentity?
}

// The event is mandatory. A legacy engine may omit metrics and attempt metadata.
private struct DownloadFrame: Decodable {
    let event: DownloadEvent
    let metrics: Metrics?
    let attempt: JobAttempt?
    let accepted: JobAttempt?

    init(from decoder: Decoder) throws {
        event = try DownloadEvent(from: decoder)
        metrics = try? Metrics(from: decoder)
        attempt = try? JobAttempt(from: decoder)
        if case .accepted = event { accepted = try? JobAttempt.Reply(from: decoder).result }
        else { accepted = nil }
    }
}

extension DownloadTask {
    mutating func setDelivery(gaps: Int?, seconds: Double?, cleanupFailed: Bool) {
        status = .delivered
        message = ""
        if let gaps, gaps > 0 {
            status = .incomplete
            message = "内容不完整，跳过 \(gaps) 片"
            if let seconds { message += "，约 \(seconds) 秒" }
            message += "。"
        }
        if cleanupFailed { message += "成品已交付，清理异常，请核对保留材料。" }
    }
}

extension WindowSession {
    func prepare(_ url: URL, selecting: Bool = false) -> DirectoryIdentity? {
        if !selecting, defaultFolder == url, chosenDirectory == nil {
            try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: false)
        }
        var info = stat()
        guard url.isFileURL, lstat(url.path, &info) == 0, info.st_mode & S_IFMT == S_IFDIR,
              access(url.path, W_OK | X_OK) == 0 else {
            notice = "保存目录不可用，请检查权限或另选可写目录。"
            return nil
        }
        let identity = DirectoryIdentity(device: info.st_dev, inode: info.st_ino)
        if !selecting, directory == url {
            if let chosenDirectory, identity != chosenDirectory {
                notice = "保存目录已被替换，请重新选择目录。"
                return nil
            }
            chosenDirectory = identity
        }
        return identity
    }

    public func changeDirectory(_ url: URL) {
        guard let identity = prepare(url, selecting: true) else { settingsMessage = notice; return }
        if library != nil { saveDirectory(url, identity: identity); return }
        directory = url
        chosenDirectory = identity
        notice = "已切换保存目录，已提交任务的位置保持不变。"
    }

    public func openDirectory() {
        if ready, prepare(directory) != nil, !NSWorkspace.shared.open(directory) {
            notice = "无法打开保存目录，请检查路径和访问权限。"
        }
    }

    public func open(_ task: DownloadTask, reveal: Bool = false) {
        guard let path = task.path, let receipt = task.receipt else {
            notice = "无法确认成品位置，请检查保存目录。"
            return
        }
        let file = URL(fileURLWithPath: path)
        let unavailable = "成品已移动、被替换或不可访问，请检查保存目录。"
        guard let current = FileIdentity(file), current.sameObject(as: receipt) else {
            notice = unavailable
            return
        }
        if task.deliveredAt != nil {
            guard !historyBusy, history.contains(where: { $0.id == task.id }),
                  FileIdentity(file) == current, originalDirectoryMatches(task) else {
                notice = unavailable
                return
            }
        } else if current == receipt {
            present(file, reveal: reveal)
            return
        }
        guard let digest = task.sha256 else {
            notice = unavailable
            return
        }
        let id = FileCheck(task: task.id, path: path)
        guard checkingFiles[id] == nil else { return }
        notice = "正在核对成品内容…"
        let check = Task.detached(priority: .userInitiated) {
            current.matchesContents(of: file, expected: digest)
        }
        checkingFiles[id] = check
        Task { [weak self] in
            let valid = await check.value
            guard let self, !check.isCancelled else { return }
            self.checkingFiles[id] = nil
            guard valid, FileIdentity(file) == current,
                  task.deliveredAt == nil || (self.history.contains { $0.id == task.id }
                                              && self.originalDirectoryMatches(task)) else {
                self.notice = unavailable
                return
            }
            self.present(file, reveal: reveal)
        }
    }

    private func present(_ file: URL, reveal: Bool) {
        if presentFile(file, reveal) {
            notice = reveal ? "已请求在 Finder 中显示成品。" : "已请求打开成品。"
        } else {
            notice = "无法直接播放，请在 Finder 中显示并选择播放器。"
        }
    }

    static func showFile(_ file: URL, reveal: Bool) -> Bool {
        if reveal {
            NSWorkspace.shared.activateFileViewerSelecting([file])
            return true
        }
        if file.hasDirectoryPath { return NSWorkspace.shared.open(file) }
        guard let type = UTType(filenameExtension: file.pathExtension),
              type.conforms(to: .audiovisualContent) else { return false }
        return NSWorkspace.shared.open(file)
    }

    public func cancel(_ task: DownloadTask) { stop(task, pause: false) }

    public func pause(_ task: DownloadTask) { stop(task, pause: true) }

    private func stop(_ task: DownloadTask, pause: Bool) {
        guard let i = tasks.firstIndex(where: { $0.id == task.id && $0.version == task.version }),
              pause ? tasks[i].canPause : tasks[i].canCancel else { return }
        var fields: [String: Any] = [:]
        if let job = task.jobID {
            fields["jobId"] = job
            fields["version"] = task.version
        }
        if tasks[i].active {
            guard let engineID = engineTasks.first(where: { $0.value == task.id })?.key else { return }
            fields["taskId"] = engineID
        }
        guard let id = request(pause ? "pause" : "cancel", fields) else { return }
        preparingAttempts.removeValue(forKey: task.id)?.cancel()
        cancellations[id] = (task.id, tasks[i].status)
        tasks[i].status = pause ? .pausing : .cancelling
    }

    func finishStop(_ task: UUID, previous: DownloadStatus, data: Data, error: String?) {
        struct Reply: Decodable {
            struct Result: Decodable { let job: JobRecord? }
            let result: Result
        }
        guard let i = tasks.firstIndex(where: { $0.id == task && [.pausing, .cancelling].contains($0.status) })
        else { return }
        if let error {
            tasks[i].status = previous
            notice = advice(error)
            if error == "stale_version" { refreshJobs() }
        } else if previous == .paused || previous == .failed {
            guard let record = try? JSONDecoder().decode(Reply.self, from: data).result.job,
                  record.jobId == tasks[i].jobID, record.version > tasks[i].version,
                  record.destination != nil, record.status == .cancelled else {
                tasks[i].status = .unknown
                tasks[i].message = advice("unknown_outcome")
                refreshJobs()
                return
            }
            merge(record)
        }
    }

    func latest(_ card: ResultCard) -> DownloadTask? {
        if let same = tasks.first(where: { $0.cardID == card.id && $0.formatID == card.formatID }) { return same }
        guard let url = videoURL(card.source) else { return nil }
        return tasks.first { $0.cardID != card.id && $0.videoURL == url && ($0.active || $0.status == .unknown) }
    }

    public func canDownload(_ card: ResultCard) -> Bool {
        guard ready, !savingSettings, card.validName, cards.contains(where: { $0.id == card.id && !$0.expired }) else { return false }
        guard let last = latest(card) else { return true }
        return !last.active && ![.unknown, .failed, .paused].contains(last.status)
    }

    public func download(_ card: ResultCard) {
        guard canDownload(card) else { return }
        if let done = tasks.first(where: {
            $0.cardID == card.id && $0.formatID == card.formatID && $0.path != nil
        }) {
            duplicate = done
        } else if let identity = prepare(directory) {
            submit(card, to: directory, identity: identity, customName: card.customName)
        }
    }

    public func anotherCopy() {
        defer { duplicate = nil }
        guard let done = duplicate, var card = cards.first(where: { $0.id == done.cardID }) else { return }
        card.formatID = done.formatID
        guard canDownload(card), let identity = prepare(directory) else { return }
        submit(card, to: directory, identity: identity, customName: card.customName)
    }

    public func retry(_ task: DownloadTask, directory: URL? = nil) {
        if task.canResume { resume(task, directory: directory); return }
        guard ready, tasks.contains(where: { $0.id == task.id && $0.canRetry }) else { return }
        guard var card = cards.first(where: { $0.id == task.cardID && !$0.expired }) else {
            notice = advice("invalid_selection")
            return
        }
        card.formatID = task.formatID
        let folder = directory ?? task.directory
        guard latest(card)?.id == task.id, let identity = prepare(folder, selecting: directory != nil) else { return }
        guard directory != nil || identity == task.directoryIdentity else {
            notice = "原保存目录已被替换，请使用「换目录重试」重新选择。"
            return
        }
        if submit(card, to: folder, identity: identity) != nil,
           let original = tasks.firstIndex(where: { $0.id == task.id }) {
            tasks[original].canRetry = false
        }
    }

    @discardableResult
    func submit(_ card: ResultCard, to folder: URL, identity: DirectoryIdentity, customName: String? = nil) -> Int? {
        let id = nextID()
        guard let format = card.item.formats.first(where: { $0.formatId == card.formatID }),
              let selection = card.item.select(formatId: card.formatID),
              send(try? selection.downloadRequest(id: id, directory: folder,
                                                   expectedDirectory: (identity.device, identity.inode),
                                                   basename: customName?.trimmingCharacters(in: .whitespaces),
                                                   operationID: library == nil ? nil : UUID().uuidString,
                                                   subtitles: supportsSubtitles && saveSubtitles && format.kind == "video")) else {
            notice = "未能提交，请重新解析后再试。"
            return nil
        }
        var task = DownloadTask(cardID: card.id, title: card.item.title, formatID: card.formatID,
                                label: format.label, directory: folder, directoryIdentity: identity)
        if card.revision != nil {
            task.accessSite = URL(string: card.source)?.host.flatMap(AccountSite.forHost)?.rawValue ?? ""
        }
        if !cards.contains(where: { $0.parseID == card.parseID && $0.id != card.id }) {
            task.videoURL = videoURL(card.source)
        }
        task.subtitles = supportsSubtitles && saveSubtitles && format.kind == "video"
        task.size = format.size
        task.basename = customName ?? (includesQuality ? format.basenameQuality : format.basenameTitle)
        tasks.insert(task, at: 0)
        requestIDToTask[id] = task.id
        submittedVideo(card, request: id)
        reportDownload(task)
        return id
    }

    func receiveDownload(_ data: Data) {
        guard let frame = try? JSONDecoder().decode(DownloadFrame.self, from: data) else { return }
        let event = frame.event, details = frame.metrics
        if library != nil, let attempt = frame.attempt, let i = index(attempt.taskId) {
            guard tasks[i].jobID == attempt.jobId, tasks[i].version <= attempt.version else { return }
            tasks[i].version = attempt.version
        }
        switch event {
        case let .accepted(id, taskID):
            guard let key = requestIDToTask.removeValue(forKey: id),
                  let i = tasks.firstIndex(where: { $0.id == key }) else { return }
            if let previous = pendingAttempts.removeValue(forKey: id) {
                guard let attempt = frame.accepted,
                      attempt.jobId == previous.jobID, attempt.version > previous.version,
                      tasks[i].version == previous.version else {
                    tasks[i].status = .unknown
                    tasks[i].message = advice("unknown_outcome")
                    refreshJobs()
                    return
                }
                // Keep the job, but invalidate previous attempt notifications and UI callbacks.
                tasks[i].id = UUID()
            }
            batch?.resolve(id, rejection: nil)
            engineTasks[taskID] = tasks[i].id
            if library != nil, let attempt = frame.accepted {
                tasks[i].jobID = attempt.jobId
                tasks[i].version = attempt.version
                tasks[i].attemptID = taskID
            }
            tasks[i].status = .accepted
            receivedVideo(id, task: tasks[i])
        case let .rejected(id, code):
            rejected(id, code)
        case let .missingTool(id, _):
            rejected(id, "missing_tool")
        case let .progress(taskID, progress, post, eta):
            guard let i = index(taskID) else { return }
            var task = tasks[i]
            task.progress = (0...1).contains(progress) ? progress : nil
            task.post = post.flatMap { (0...1).contains($0) ? $0 : nil }
            task.postETA = eta
            task.stage = details?.stage
            task.speed = details?.speed
            task.eta = details?.eta
            task.downloaded = details?.downloaded
            task.total = details?.total
            switch task.stage {
            case "queued": task.status = .accepted
            case "saving":
                task.status = .processing
                task.post = nil
                task.postETA = nil
            case "verifying" where task.post == nil:
                task.status = .processing
                task.postETA = nil
            case "merging", "processing", "verifying": task.status = .processing
            default: task.status = progress >= 1 || post != nil ? .processing : .downloading
            }
            if [.pausing, .cancelling].contains(tasks[i].status) {
                if let key = cancellations.first(where: { $0.value.0 == task.id })?.key {
                    cancellations[key] = (task.id, task.status)
                }
                task.status = tasks[i].status
            }
            tasks[i] = task
        case let .delivered(taskID, path), let .deliveredWithGaps(taskID, path, _, _):
            guard let i = index(taskID) else { return }
            engineTasks.removeValue(forKey: taskID)
            var task = tasks[i]
            task.subtitles = details?.subtitles ?? task.subtitles
            task.subtitleResults = details?.subtitleResults ?? []
            task.reconciling = false
            task.path = path
            if DirectoryIdentity.isDirectChild(path, of: task.directory.path) {
                // Never adopt a same-name replacement while this frame waits for the main thread.
                task.receipt = details?.identity
                task.sha256 = details?.sha256
            }
            if case let .deliveredWithGaps(_, _, count, seconds) = event {
                task.setDelivery(gaps: count, seconds: seconds, cleanupFailed: details?.code != nil)
            } else {
                task.setDelivery(gaps: nil, seconds: nil, cleanupFailed: details?.code != nil)
            }
            tasks[i] = task
            reportDownload(task)
        case let .paused(taskID):
            guard let i = index(taskID) else { return }
            engineTasks.removeValue(forKey: taskID)
            tasks[i].status = .paused
            tasks[i].message = ""
        case let .failed(taskID, code), let .cancelled(taskID, code):
            guard let i = index(taskID) else { return }
            engineTasks.removeValue(forKey: taskID)
            if let results = details?.subtitleResults { tasks[i].subtitleResults = results }
            if case .cancelled = event, code == nil, !tasks[i].reconciling {
                tasks[i].status = .cancelled
                reportDownload(tasks[i])
            } else {
                failure(i, code ?? "download_failed", rejected: false, detail: details?.detail)
            }
        }
    }

    private func index(_ taskID: String) -> Int? {
        guard let key = engineTasks[taskID] else { return nil }
        return tasks.firstIndex { $0.id == key }
    }

    private func rejected(_ id: Int, _ code: String) {
        guard let key = requestIDToTask.removeValue(forKey: id),
              let i = tasks.firstIndex(where: { $0.id == key }) else { return }
        if let previous = pendingAttempts.removeValue(forKey: id) {
            if tasks[i].version == previous.version {
                tasks[i] = previous
                tasks[i].requireRecovery(code)
                tasks[i].message = advice(code)
            }
            notice = advice(code)
            if code == "stale_version" { refreshJobs() }
            return
        }
        defer { receivedVideo(id, task: tasks[i], code: code) }
        if library != nil && code == "stale_version" {
            // A duplicate operation may already have a durable job. Do not
            // generate a fresh operation identifier through ordinary retry.
            notice = "这次提交已有记录，请查看下载和历史，核对结果后再操作。"
            batch?.resolve(id, rejection: notice)
            tasks[i].status = .unknown
            tasks[i].message = notice
            refreshJobs()
            return
        }
        batch?.resolve(id, rejection: advice(code))
        failure(i, code, rejected: true)
    }

    private func failure(_ i: Int, _ code: String, rejected: Bool, detail: String? = nil) {
        var task = tasks[i]
        let code = task.reconciling || detail == "unknown" ? "unknown_outcome" : code
        task.reconciling = false
        task.status = code == "unknown_outcome" || code == "ownership_changed" ? .unknown : .failed
        if rejected && task.status == .failed { task.videoURL = nil }
        task.requireRecovery(code)
        task.message = (rejected ? "未受理。" : "") + advice(code, detail: detail)
        // A failure may arrive after the original selection was cleared or expired.
        task.canRetry = task.jobID == nil && task.status == .failed && code != "interrupted" && code != "invalid_selection"
            && cards.contains { $0.id == task.cardID && !$0.expired }
        if code == "invalid_selection", let index = cards.firstIndex(where: { $0.id == task.cardID }) {
            expire(index)
        }
        tasks[i] = task
        reportDownload(task)
    }

    func advice(_ code: String, detail: String? = nil) -> String {
        if code != "unknown_outcome", code != "ownership_changed" {
            switch detail {
            case "transfer": return "传输不完整，未交付文件。请检查网络或换一个来源。"
            case "decode": return "音视频解码失败，未交付文件。请换一个格式或来源。"
            case "duration": return "音视频时长或覆盖范围未通过核验，未交付文件。重下同一格式可能无效，请核对来源或换一个格式。"
            case "changed": return "文件内容发生变化，未交付文件。请检查保存目录与保留材料。"
            default: break
            }
        }
        switch code {
        case "access_expired": return "登录已失效或已退出，请用原账号重新登录后再试。"
        case "access_denied": return "当前账号无权访问所选内容，请核对站点权限或重新解析。"
        case "invalid_task": return "任务状态已发生变化，请查看最新进度后再操作。"
        case "source_required": return "未保留可用来源，请补充原作品链接。"
        case "restart_required": return "无法确认已有进度。若从头下载，将重新消耗整份文件的流量。"
        case "selection_changed": return "作品或格式已变化，请核对原链接。需要不同格式时，请重新解析并新建任务。"
        case "inspect_required": return "上次传输意外中断。请先核对保存位置，确认后可从头下载。"
        case "invalid_name": return "文件名不可用，请缩短名称并移除路径或特殊字符。"
        case "library_busy": return "另一个实例正在使用资料库，请先退出它，再重启引擎。"
        case "library_newer": return "资料库版本较新，请使用新版应用打开。"
        case "library_invalid": return "无法安全读取资料库，请保留原件并检查目录和数据。"
        case "library_write": return "未能保存资料，请检查可用空间和目录权限后重试。"
        case "stale_version": return "记录已有更改，请刷新后再试。"
        case "invalid_selection": return "选择已失效，请重新解析，确认格式后再下载。"
        case "proxy_failed": return "经代理的请求失败，请检查系统代理与网络连接后重试。"
        case "proxy_unsupported": return "暂不支持当前代理，请检查系统的 HTTP 和 HTTPS 代理配置。"
        case "network_failed": return "网络请求失败，请检查连接后重试。"
        case "site_restricted": return "网站限制访问或要求登录。请在网站账号中复查登录，或尝试其他公开内容。"
        case "share_required": return "小红书未返回笔记内容。请从“分享”重新复制完整链接，或复查本站登录和作品权限。"
        case "invalid_media", "incomplete_media", "content_changed":
            return "媒体不完整或未通过核验，请检查来源后重新解析。"
        case "unknown_outcome": return "结果未知，请先核对保存目录和保留材料，勿重复下载。"
        case "ownership_changed": return "文件归属有变化，请核对实际位置和保留材料。"
        case "interrupted": return "任务已中断，无法自动恢复，请核对保存目录。"
        case "merge_failed": return "合并失败，请检查媒体工具和可用空间。"
        case "missing_tool": return "缺少媒体工具，请检查 FFmpeg 和 ffprobe。"
        case "unsafe_destination": return "保存目录不可用，请另选可写目录。"
        case "cross_device": return "无法安全跨卷交付，请选择本机同卷目录。"
        case "insufficient_space": return "磁盘空间不足，请检查临时卷和目标卷。"
        case "busy": return "引擎忙，请稍后重试。"
        default: return "操作失败，请检查链接和保存目录。"
        }
    }
}

struct DirectoryIdentity: Equatable {
    let device: dev_t
    let inode: ino_t

    // Python's Path collapses repeated separators. Do not resolve aliases or '..'.
    static func isDirectChild(_ path: String, of directory: String) -> Bool {
        guard directory.unicodeScalars.first == "/", path.unicodeScalars.first == "/", path.unicodeScalars.last != "/",
              !path.contains("\0") else { return false }
        let parts = path.unicodeScalars.split(separator: "/").map(String.init)
        return !parts.contains(".") && !parts.contains("..")
            && parts.dropLast().elementsEqual(directory.unicodeScalars.split(separator: "/").map(String.init))
    }
}
