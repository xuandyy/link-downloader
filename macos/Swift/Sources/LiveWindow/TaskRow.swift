import SwiftUI
import LiveSession

func timeText(_ seconds: Double) -> String? {
    guard seconds >= 0, let value = Int(exactly: seconds.rounded(.up)) else { return nil }
    let minutes = String(format: "%02d:%02d", value / 60 % 60, value % 60)
    return value >= 3600 ? "\(value / 3600):" + minutes : minutes
}

extension DownloadStatus {
    var icon: String {
        switch self {
        case .submitting, .accepted, .pausing, .cancelling: return "clock"
        case .paused: return "pause.circle"
        case .downloading: return "arrow.down.circle"
        case .processing: return "gearshape"
        case .delivered: return "checkmark.circle"
        case .incomplete: return "exclamationmark.triangle"
        case .failed, .cancelled: return "xmark.circle"
        case .unknown: return "questionmark.circle"
        }
    }

    var color: Color {
        switch self {
        case .processing, .unknown: return .info
        case .delivered: return Color(0x3f7a2e, 0x8cc26a)
        case .incomplete: return Color(0x9a6a12, 0xdcaa4f)
        case .failed: return Color(0xc0392f, 0xeb6263)
        default: return .detail
        }
    }

    func fraction(progress: Double?, post: Double?) -> Double? {
        switch self {
        case .downloading: return progress
        case .processing: return post
        default: return nil
        }
    }
}

struct TaskRow: View {
    let task: DownloadTask
    let session: WindowSession
    let showTitle: Bool
    @State private var source = ""
    @State private var confirmingRestart = false
    @State private var retryDirectory: URL?

    private var fraction: Double? {
        task.status.fraction(progress: task.progress, post: task.post)
    }

    private var status: String {
        if task.reconciling && task.active && task.status != .cancelling { return "正在核对成品" }
        switch task.status {
        case .submitting: return "正在提交"
        case .accepted: return task.stage == "queued" ? "排队中" : "已受理"
        case .paused: return "已暂停"
        case .downloading: return "正在下载"
        case .processing:
            let prefix = task.progress == 1 ? "下载 100% · " : ""
            switch task.stage {
            case "merging": return prefix + "正在合并"
            case "verifying": return prefix + "正在核验"
            case "saving": return prefix + "正在保存，等待交付确认"
            default: return prefix + "正在处理"
            }
        case .pausing: return "暂停中，正在等待保存确认"
        case .cancelling: return "取消中，正在等待停止确认"
        case .delivered: return "已完成"
        case .incomplete: return "已完成，内容不完整"
        case .cancelled: return "已取消"
        case .failed: return "下载失败"
        case .unknown: return "结果未知，请核对保存位置"
        }
    }

    private var details: String {
        var parts = [String]()
        if let fraction, (0...1).contains(fraction) {
            parts.append("\(Int(fraction * 100))%")
        }
        if task.status == .downloading {
            let sizes = [task.downloaded, task.total].compactMap { $0 }.map {
                ByteCountFormatter.string(fromByteCount: $0, countStyle: .file)
            }
            if !sizes.isEmpty {
                let prefix = task.downloaded == nil ? "共 " : (task.total == nil ? "已下载 " : "")
                parts.append(prefix + sizes.joined(separator: " / "))
            }
            if let speed = task.speed, speed > 0, let bytes = Int64(exactly: speed.rounded()) {
                parts.append(ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file) + "/s")
            }
        }
        if let eta = task.status == .processing ? task.postETA : task.eta,
           eta > 0, let remaining = timeText(eta) {
            parts.append("剩余约 " + remaining)
        }
        return parts.joined(separator: " · ")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            if showTitle {
                Text(task.title).font(.system(size: 14, weight: .semibold)).lineLimit(1).help(task.title)
            }
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 5) {
                    Text([task.label, task.basename].compactMap { $0 }.joined(separator: " · ")).lineLimit(1).help(task.label)
                    let destination = task.path ?? task.directory.path
                    Text(destination).font(.caption).foregroundColor(.hint)
                        .lineLimit(1).truncationMode(.middle).help(destination)
                }
                Spacer()
                actions
            }
            HStack(spacing: 12) {
                Label(status, systemImage: task.status.icon)
                    .foregroundColor(task.status.color)
                if task.loginRequired && task.canResume {
                    Text("需原账号").foregroundColor(.detail)
                }
                if task.status == .downloading || task.status == .processing {
                    Text(details).foregroundColor(.detail).monospacedDigit()
                }
            }
            if let fraction, (0...1).contains(fraction) {
                ProgressView(value: fraction)
                    .tint(task.status == .processing ? Color.info : .brand)
            }
            if task.subtitles && task.subtitleResults.isEmpty {
                Label(task.active || task.canResume ? "已选择外挂字幕" : "字幕尚未确认", systemImage: "captions.bubble")
                    .foregroundColor(.detail)
            }
            ForEach(task.subtitleResults.indices, id: \.self) { index in
                let track = task.subtitleResults[index]
                HStack {
                    Label(track.summary, systemImage: "captions.bubble")
                        .foregroundColor(.detail).lineLimit(2)
                    Spacer()
                    if track.status == "delivered" {
                        Button("定位字幕") { session.revealSubtitle(track, for: task) }
                            .help(track.path ?? "")
                    }
                }
            }
            if task.canResume && task.needsSource {
                TextField("粘贴原作品链接或分享文本", text: $source).textFieldStyle(.roundedBorder)
            }
            if !task.message.isEmpty {
                Text(task.message).fixedSize(horizontal: false, vertical: true)
                    .foregroundColor(task.status.color)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .alert("从头下载这份文件？", isPresented: $confirmingRestart) {
            Button("返回", role: .cancel) { retryDirectory = nil }
            Button("从头下载") {
                session.resume(task, directory: retryDirectory, source: source, fromStart: true)
                retryDirectory = nil
            }
        } message: {
            let size = task.size.map { "预计 " + ByteCountFormatter.string(fromByteCount: $0, countStyle: .file) + "。" }
            Text("已有进度无法安全复用，重新获取会消耗整份文件的流量。" + (size ?? ""))
        }
    }

    private func resume(in directory: URL?) {
        if task.needsRestart {
            retryDirectory = directory
            confirmingRestart = true
        } else {
            session.resume(task, directory: directory, source: source)
        }
    }

    @ViewBuilder
    private var actions: some View {
        if task.status == .unknown {
            Button("打开原目录") { session.openOriginalDirectory(task) }
            if task.jobID != nil {
                Button("重新核对") { session.reconcile(task) }
                    .buttonStyle(DownloadButtonStyle())
                    .disabled(!session.ready)
            }
        } else if task.canCancel {
            if task.canResume {
                HStack {
                    Button("换目录…") { chooseFolder(retry: true) { resume(in: $0) } }
                    Button(task.needsRestart ? "从头下载…" : task.status == .paused ? "继续" : "重试") {
                        resume(in: nil)
                    }.buttonStyle(DownloadButtonStyle())
                }.disabled(!session.ready || (task.needsSource && source.isEmpty))
            }
            if task.canPause {
                Button("暂停") { session.pause(task) }.disabled(!session.ready)
            }
            Button("取消") { session.cancel(task) }
                .disabled(!session.ready)
                .accessibilityLabel("取消" + task.title + " " + task.label)
        } else if task.status == .delivered || task.status == .incomplete {
            Button("在 Finder 中显示") { session.open(task, reveal: true) }
            Button("打开") { session.open(task) }.buttonStyle(DownloadButtonStyle())
        } else if task.canRetry {
            Button("换目录重试…") {
                chooseFolder(retry: true) { session.retry(task, directory: $0) }
            }.disabled(!session.ready)
            Button("重试") { session.retry(task) }
                .buttonStyle(DownloadButtonStyle())
                .help("按原格式和原目录重试")
                .disabled(!session.ready)
        }
    }
}
