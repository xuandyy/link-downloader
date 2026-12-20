import Foundation
import MediaClient

extension WindowSession {
    public var usesDefaultDirectory: Bool { preferences?.directory == nil && directory == defaultFolder }

    public func resetDirectory() {
        saveDirectory(nil, identity: nil)
    }

    public var includesQuality: Bool { preferences?.naming != "title" }

    public func useQualityInName(_ enabled: Bool) {
        saveDirectory(preferences?.directory, identity: preferences?.identity.map {
            DirectoryIdentity(device: $0.device, inode: $0.inode)
        }, naming: enabled ? "quality" : "title")
    }

    public func basename(_ card: ResultCard) -> String? {
        card.customName ?? (includesQuality ? card.format?.basenameQuality : card.format?.basenameTitle)
    }

    public func rename(_ card: ResultCard, to name: String?) {
        guard library != nil, let index = cards.firstIndex(where: { $0.id == card.id && !$0.expired }) else { return }
        cards[index].customName = name
    }

    func saveDirectory(_ url: URL?, identity: DirectoryIdentity?, naming: String? = nil) {
        guard ready, let preferences, !savingSettings else { return }
        var fields: [String: Any] = ["version": preferences.version, "naming": naming ?? preferences.naming]
        if let url, let identity {
            fields["directory"] = url.path
            fields["directoryDevice"] = String(identity.device)
            fields["directoryInode"] = String(identity.inode)
        }
        guard let id = request("settings", fields) else { return }
        settingsRequest = id
        savingSettings = true
        settingsMessage = "正在保存…"
    }

    func receiveSettings(_ data: Data, error: String?, opening: Bool) {
        struct Reply: Decodable { let result: LibrarySettings }
        settingsRequest = nil
        savingSettings = false
        if let error {
            settingsMessage = advice(error)
            notice = settingsMessage
            if error == "stale_version", !refreshingSettings, let id = request("settings", [:]) {
                settingsRequest = id
                refreshingSettings = true
                savingSettings = true
            }
            return
        }
        guard let result = try? JSONDecoder().decode(Reply.self, from: data).result else { return }
        preferences = result
        directory = result.directory ?? defaultFolder
        chosenDirectory = result.identity.map { DirectoryIdentity(device: $0.device, inode: $0.inode) }
        settingsMessage = opening ? "" : (refreshingSettings ? "设置已更改，已重新读取。请重新选择。" : "设置已保存。")
        refreshingSettings = false
        notice = settingsMessage
        ready = true
        if opening {
            if tasks.contains(where: { $0.status == .unknown }) {
                notice = "上次断开时有任务未确认，请查看下载和历史，核对保存目录后再操作。"
            }
            tasks.removeAll { ($0.jobID != nil && $0.path == nil) || $0.status == .unknown }
            refreshJobs()
        }
    }
}
