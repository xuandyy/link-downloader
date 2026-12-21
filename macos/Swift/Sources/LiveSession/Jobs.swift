import Foundation
import MediaClient

struct JobPage: Decodable {
    struct Page: Decodable {
        let items: [JobRecord]
        let next: String?
    }
    let result: Page
}

struct JobRecord: Decodable {
    enum Status: String, Decodable { case active, paused, failed, unknown, delivered, cancelled }
    let jobId, taskId, title, label, directory, directoryDevice, directoryInode, basename: String
    let version: Int
    let status: Status
    let code, detail, accessSite: String?
    let size: Int64?
    let deliveredAt, missingSeconds: Double?
    let missingFragments: Int?
    let path: String?
    let subtitles: Bool?
    let subtitleResults: [SubtitleResult]?
    let identity: FileIdentity?
    let sha256: Data?
    var destination: DirectoryIdentity? {
        guard let device = Int32(directoryDevice), let inode = UInt64(directoryInode),
              directory.hasPrefix("/"), !directory.contains("\0") else { return nil }
        return DirectoryIdentity(device: device, inode: inode)
    }
}

extension WindowSession {
    public var hasMoreJobs: Bool { jobsCursor != nil }

    public func loadMoreJobs() {
        guard ready, library != nil, !loadingJobs else { return }
        jobsError = ""
        jobsRequest = request("jobs", jobsCursor.map { ["cursor": $0] } ?? [:])
        loadingJobs = jobsRequest != nil
    }

    public func refreshJobs() {
        guard !loadingJobs else { return }
        jobsCursor = nil
        loadMoreJobs()
    }

    func receiveJobs(_ data: Data, error: String?) {
        jobsRequest = nil
        loadingJobs = false
        guard let page = try? JSONDecoder().decode(JobPage.self, from: data).result,
              page.items.allSatisfy({ $0.destination != nil && !$0.jobId.isEmpty && $0.version > 0 }) else {
            jobsError = error.map { advice($0) } ?? "无法读取任务，请重新加载。"
            if error == "stale_version" { jobsCursor = nil }
            return
        }
        jobsCursor = page.next
        for record in page.items { merge(record) }
    }

    func merge(_ record: JobRecord) {
        guard let destination = record.destination else { return }
        let existing = tasks.firstIndex { $0.jobID == record.jobId }
        if let existing, tasks[existing].version >= record.version { return }
        var task = existing.map { tasks[$0] } ?? DownloadTask(
            cardID: UUID(), title: record.title, formatID: "", label: record.label,
            directory: URL(fileURLWithPath: record.directory, isDirectory: true), directoryIdentity: destination)
        task.jobID = record.jobId
        task.version = record.version
        task.attemptID = record.taskId
        task.basename = record.basename
        task.size = record.size
        task.accessSite = record.accessSite
        task.subtitles = record.subtitles ?? false
        task.subtitleResults = record.subtitleResults ?? []
        task.requireRecovery(record.code)
        task.message = record.code.map { advice($0, detail: record.detail) } ?? ""
        switch record.status {
        case .active:
            guard let existing, tasks[existing].active else { return }
        case .paused: task.status = .paused
        case .failed: task.status = .failed
        case .unknown:
            task.status = .unknown
            if task.message.isEmpty { task.message = advice("unknown_outcome") }
        case .cancelled: task.status = .cancelled
        case .delivered: return
        }
        if let existing { tasks[existing] = task } else { tasks.append(task) }
    }
}

extension WindowSession {
    func originalDirectoryMatches(_ task: DownloadTask) -> Bool {
        var info = stat()
        return lstat(task.directory.path, &info) == 0 && info.st_mode & S_IFMT == S_IFDIR
            && DirectoryIdentity(device: info.st_dev, inode: info.st_ino) == task.directoryIdentity
    }

    public func openOriginalDirectory(_ task: DownloadTask) {
        guard originalDirectoryMatches(task) else {
            notice = "原保存目录已被替换或不可访问，请先核对位置。"
            return
        }
        if !presentFile(task.directory, false) { notice = "无法打开原保存目录。" }
    }

    public func reconcile(_ task: DownloadTask) {
        guard task.status == .unknown else { return }
        startAttempt(task, method: "reconcile")
    }

    public func resume(_ task: DownloadTask, directory: URL? = nil,
                       source: String = "", fromStart: Bool = false) {
        guard let current = tasks.first(where: { $0.id == task.id && $0.version == task.version }),
              current.canResume, !current.needsRestart || fromStart,
              !current.needsSource || !source.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        var options: [String: Any] = [:]
        if fromStart { options["fromStart"] = true }
        if !source.isEmpty { options["url"] = source }
        if let directory {
            guard let identity = prepare(directory, selecting: true) else { return }
            options["directory"] = directory.path
            options["directoryDevice"] = String(identity.device)
            options["directoryInode"] = String(identity.inode)
        }
        let method = task.status == .paused ? "continue" : "retry"
        guard let key = current.accessSite else {
            startAttempt(current, method: method, options: options)
            return
        }
        guard supportsGrants, let site = AccountSite(rawValue: key), accountsUnlocked else {
            notice = "请先在网站账号解锁并登录原账号，再继续。"
            return
        }
        guard preparingAttempts.insert(current.id).inserted else { return }
        Task {
            defer { preparingAttempts.remove(current.id) }
            if !hasActiveWebLogin {
                if await accounts.needsBrowserRefresh(site) {
                    _ = await accounts.refreshBrowserSites(force: false)
                } else if site == .bilibili, await accounts.needsBilibiliRefresh() {
                    _ = await accounts.refreshBilibili(force: false)
                }
            }
            guard let grant = await accounts.authorization(site), await grants.install(key, grant) else {
                notice = advice("access_expired")
                return
            }
            guard preparingAttempts.contains(current.id), ready else { return }
            options["accessRevision"] = grant.version.uuidString
            startAttempt(current, method: method, options: options)
        }
    }

    func startAttempt(_ task: DownloadTask, method: String, options: [String: Any] = [:]) {
        guard let job = task.jobID, let i = tasks.firstIndex(where: {
            $0.id == task.id && $0.version == task.version && $0.status == task.status && !$0.active
        }) else { return }
        var fields = options
        fields["jobId"] = job
        fields["version"] = task.version
        guard let id = request(method, fields) else { return }
        requestIDToTask[id] = task.id
        pendingAttempts[id] = tasks[i]
        tasks[i].status = .submitting
        tasks[i].reconciling = method == "reconcile"
        tasks[i].message = ""
        tasks[i].stage = nil
        tasks[i].progress = nil
        tasks[i].post = nil
        tasks[i].downloaded = nil
        tasks[i].needsRestart = false
        if let path = fields["directory"] as? String,
           let device = (fields["directoryDevice"] as? String).flatMap(Int32.init),
           let inode = (fields["directoryInode"] as? String).flatMap(UInt64.init) {
            tasks[i].directory = URL(fileURLWithPath: path, isDirectory: true)
            tasks[i].directoryIdentity = DirectoryIdentity(device: device, inode: inode)
        }
        if method != "reconcile" { reportDownload(tasks[i]) }
    }
}
