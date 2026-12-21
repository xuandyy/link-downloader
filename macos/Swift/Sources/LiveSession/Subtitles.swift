import Foundation

public struct SubtitleResult: Decodable {
    public let status: String
    public let language, kind, path, code: String?
    let identity: FileIdentity?
    let sha256: Data?

    public var summary: String {
        let type: String
        switch kind {
        case "manual": type = "人工字幕"
        case "automatic": type = "自动字幕"
        case "translated": type = "翻译字幕"
        default: type = "外挂字幕"
        }
        let name = [language, type].compactMap { $0 }.joined(separator: " · ")
        switch (status, code) {
        case ("delivered", _): return name + "已保存"
        case ("missing", _): return "没有可用的字幕"
        case ("failed", "subtitle_login_required"): return "B 站要求登录后才能获取字幕"
        case ("failed", "access_expired"): return name + "获取失败，登录已失效或已退出，请重新登录"
        case ("failed", "access_denied"): return name + "访问受限，请核对账号权限"
        case ("failed", "invalid_subtitle"): return name + "格式或内容无效"
        case ("failed", "save_failed"): return name + "保存失败，请检查目录与空间"
        case ("failed", "interrupted"): return name + "已中断"
        case ("failed", _): return name + "获取失败，请检查网络与权限"
        default: return name + "结果未知，请核对保存目录"
        }
    }
}

extension WindowSession {
    public func revealSubtitle(_ track: SubtitleResult, for task: DownloadTask) {
        guard track.status == "delivered", let path = track.path, path.hasPrefix("/"),
              !path.contains("\0"), path.hasSuffix(".srt"),
              URL(fileURLWithPath: path).deletingLastPathComponent().path == task.directory.path,
              let digest = track.sha256, digest.count == 32, let identity = track.identity,
              originalDirectoryMatches(task),
              task.subtitleResults.contains(where: { $0.path == path && $0.identity == identity && $0.sha256 == digest })
        else {
            notice = "无法确认字幕位置，请核对原保存目录。"
            return
        }
        var file = task
        file.receipt = identity
        file.sha256 = digest
        file.path = path
        open(file, reveal: true)
    }
}
