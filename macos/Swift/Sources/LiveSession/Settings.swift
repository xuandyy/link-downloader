import Foundation
import MediaClient

extension WindowSession {
    public var usesDefaultDirectory: Bool { preferences?.directory == nil && directory == defaultFolder }

    public func resetDirectory() {
        saveDirectory(nil, identity: nil)
    }

    func saveDirectory(_ url: URL?, identity: DirectoryIdentity?) {
        guard ready, let preferences, !savingSettings else { return }
        var fields: [String: Any] = ["version": preferences.version, "naming": preferences.naming]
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
    }
}
