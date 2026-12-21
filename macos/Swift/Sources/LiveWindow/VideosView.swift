import SwiftUI
import LiveSession

struct VideosView: View {
    @ObservedObject var session: WindowSession

    var body: some View {
        if let list = session.videoList {
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    Text("选择视频").font(.title2.bold())
                    Spacer()
                    Button("关闭", action: session.closeVideos).keyboardShortcut(.cancelAction)
                }
                Text(list.title).lineLimit(1)
                HStack {
                    Text("已读 \(list.entries.count)" + (list.total.map { " / \($0)" } ?? ""))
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
                List(list.entries) { entry in
                    Toggle(isOn: Binding(get: { list.selected.contains(entry.url) },
                                         set: { _ in session.toggleVideo(entry) })) {
                        Text(entry.title + (entry.invalid ? "（已失效）" : "")).lineLimit(2)
                    }.disabled(entry.invalid)
                }
                HStack {
                    if list.source == nil && !list.loading { Button("重新读取") { session.readVideos() } }
                    Spacer()
                    Button("仅加入解析 \(list.selected.count) 项") { session.joinVideos(download: false) }
                        .disabled(list.selected.isEmpty || session.parsing)
                        .keyboardShortcut(.defaultAction)
                }
            }
            .buttonStyle(.automatic)
            .padding(22).frame(width: 620, height: 500)
        }
    }
}
