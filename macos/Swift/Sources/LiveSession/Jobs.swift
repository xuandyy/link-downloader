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
    let code, detail: String?
    let size: Int64?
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
