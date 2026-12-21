import SwiftUI
import LiveSession

struct VideosView: View {
    @ObservedObject var session: WindowSession

    @State private var query = ""
    @State private var download = true
    @State private var cursor: String?
    @FocusState private var listFocused: Bool

    var body: some View {
        if let list = session.videoList, list.source == nil {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text(list.title).font(.title2.bold())
                    Spacer()
                    if list.loading {
                        ProgressView().controlSize(.small)
                        Button("停止读取", action: session.stopReading)
                    } else if list.sources.isEmpty {
                        if list.canLoadSources {
                            Button("查看其他来源", action: session.loadVideoSources)
                        }
                        Button("重新读取") { session.readVideos() }
                    }
                    Button("关闭", action: session.closeVideos).keyboardShortcut(.cancelAction)
                }
                if !list.message.isEmpty { Text(list.message).foregroundColor(.secondary) }
                if list.sources.isEmpty {
                    Spacer()
                } else {
                    Text("选择一个来源查看视频").foregroundColor(.secondary)
                    List(list.sources) { source in
                        Button {
                            session.switchVideos(source.key)
                        } label: {
                            HStack {
                                Text(source.label).lineLimit(1)
                                Spacer()
                                Image(systemName: "chevron.right").foregroundColor(.secondary)
                            }
                            .padding(.vertical, 6).contentShape(Rectangle())
                        }.buttonStyle(.plain).disabled(list.loading)
                    }
                }
            }
            .buttonStyle(.automatic)
            .padding(.horizontal, 24).padding(.vertical, 10)
        } else if let list = session.videoList {
            let joined = session.joinedVideoURLs
            let shown = list.filtered(query)
            let count = list.selected.subtracting(joined).count
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("选择视频").font(.title2.bold())
                    Spacer()
                    Button("关闭", action: session.closeVideos).keyboardShortcut(.cancelAction)
                }
                HStack {
                    if list.sources.count > 1 {
                        Menu(list.title) {
                            ForEach(list.sources) { source in
                                Button(source.label) { session.switchVideos(source.key) }
                            }
                        }.frame(maxWidth: 360)
                    } else { Text(list.title).lineLimit(1) }
                    Spacer()
                    if list.canLoadSources {
                        Button("查看其他来源", action: session.loadVideoSources).disabled(list.loading)
                    }
                }
                HStack {
                    Text("已读 \(list.entries.count) 条视频" + (list.total.map { " · 来源共 \($0) 项" } ?? ""))
                    if listFocused, let entry = shown.first(where: { $0.id == cursor }) {
                        Button("切换勾选 ⌘↩") {
                            if let current = session.videoList?.filtered(query).first(where: { $0.id == cursor }) {
                                session.toggleVideo(current)
                            }
                        }
                        .keyboardShortcut(.return, modifiers: .command)
                        .disabled(entry.invalid || joined.contains(entry.url))
                    }
                    Spacer()
                    if list.loading {
                        ProgressView().controlSize(.small)
                        Button("停止读取", action: session.stopReading)
                    } else if list.more {
                        Button("继续读") { session.readVideos() }
                        Button("读取剩余全部") { session.readVideos(all: true) }
                    }
                }
                if !list.message.isEmpty { Text(list.message).foregroundColor(.secondary) }
                HStack {
                    TextField("搜索已读标题", text: $query)
                    Text("筛选结果 \(shown.count) 项")
                    Button("全选") { session.selectVideos(.all, matching: query) }
                    Button("反选") { session.selectVideos(.invert, matching: query) }
                    Button("全不选") { session.selectVideos(.none, matching: query) }
                }
                List(shown, selection: $cursor) { entry in
                    Toggle(isOn: Binding(get: { list.selected.contains(entry.url) },
                                         set: { _ in session.toggleVideo(entry) })) {
                        Text(entry.title + (entry.invalid ? "（已失效）" : joined.contains(entry.url) ? "（已加入）" : ""))
                            .lineLimit(2)
                    }.disabled(entry.invalid || joined.contains(entry.url))
                        .tag(entry.id)
                }
                .focused($listFocused)
                .help("用上下键定位，按 ⌘↩ 切换勾选。")
                Toggle("解析后下载 · 仅本批选中项", isOn: $download)
                if download {
                    Text("推荐档 · 字幕\(session.saveSubtitles ? "开启" : "关闭") · \(session.directory.path)")
                        .lineLimit(1).truncationMode(.middle).help(session.directory.path)
                    Text("分集不明确时请在卡片上确认。取消勾选可逐条选档。").foregroundColor(.secondary)
                }
                HStack {
                    Button("清空全部选择", action: session.clearSelection).disabled(list.selected.isEmpty)
                    Spacer()
                    Button(download ? "加入解析并下载 \(count) 项" : "仅加入解析 \(count) 项") {
                        session.joinVideos(download: download)
                    }
                    .buttonStyle(DownloadButtonStyle())
                    .disabled(count == 0 || session.parsing || session.videoBatch?.running == true
                              || session.videoBatch?.canResume == true || (download && session.savingSettings))
                }
            }
            .onChange(of: list.source?.key) { _ in query = ""; cursor = nil }
            .buttonStyle(.automatic)
            .padding(.horizontal, 24).padding(.vertical, 10)
        }
    }
}

struct VideoProgress: View {
    @ObservedObject var session: WindowSession
    let batch: VideoBatch
    @State private var expanded = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Button(expanded ? "收起逐项结果" : "查看逐项结果") { expanded.toggle() }
                Text("本批 \(batch.rows.count) 项")
                Spacer()
                if batch.running { Button("停止后续加入", action: session.stopVideoBatch) }
                if session.canReleaseVideos {
                    Button("释放已处理结果", action: session.releaseProcessedVideos)
                }
                if batch.canResume {
                    Button("继续加入", action: session.resumeVideoBatch).disabled(session.parsing)
                }
            }
            if !batch.message.isEmpty { Text(batch.message).foregroundColor(.detail) }
            if expanded {
                List(batch.rows) { row in
                    HStack {
                        Text(row.entry.title).lineLimit(1)
                        Spacer()
                        Text(row.status).foregroundColor(.detail)
                        if row.canRetry {
                            Button("重试") { session.retryVideo(row) }
                                .disabled(session.parsing || batch.running)
                        }
                    }
                }.frame(height: 180)
            }
        }.buttonStyle(.automatic).padding(14).cardSurface()
    }
}
