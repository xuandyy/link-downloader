import SwiftUI
import LiveSession

struct HistoryView: View {
    @ObservedObject var session: WindowSession
    let back: () -> Void
    @State private var confirming = false

    var body: some View {
        VStack(spacing: 12) {
            HStack {
                Button(action: back) {
                    Image(systemName: "chevron.left").frame(width: 26, height: 30).contentShape(Rectangle())
                }.accessibilityLabel("返回上一页").help("返回上一页")
                Text("历史").font(.system(size: 15, weight: .semibold))
                Spacer()
                Button("刷新", action: session.refreshHistory).disabled(!session.ready || session.historyBusy)
                Button("清空历史…") { confirming = true }
                    .disabled(session.history.isEmpty || !session.ready || session.historyBusy)
            }
            .frame(height: 44)
            if !session.historyError.isEmpty { Text(session.historyError).foregroundColor(.red) }
            if session.history.isEmpty && session.historyError.isEmpty && !session.historyBusy && session.ready {
                Spacer()
                Label("还没有已交付的文件", systemImage: "clock.arrow.circlepath").foregroundColor(.hint)
                Spacer()
            } else {
                ScrollView {
                    LazyVStack(spacing: 12) {
                        ForEach(session.history) { item in
                            VStack(alignment: .leading, spacing: 10) {
                                TaskRow(task: item, session: session, showTitle: true)
                                HStack {
                                    if let date = item.deliveredAt {
                                        Text(date.formatted(date: .abbreviated, time: .standard))
                                    }
                                    Spacer()
                                    Button("移除记录") { session.removeHistory(item) }.help("保留原文件")
                                }.foregroundColor(.detail)
                            }.cardSurface().disabled(session.historyBusy)
                        }
                        if session.historyBusy {
                            ProgressView("正在更新历史…")
                        } else if session.hasMoreHistory {
                            Button("加载更多记录", action: session.loadMoreHistory).buttonStyle(DownloadButtonStyle())
                        }
                    }.frame(maxWidth: 860).frame(maxWidth: .infinity)
                }
            }
            HStack {
                Text(session.notice).foregroundColor(.detail)
                Spacer()
                if session.disconnected { Button("重启引擎", action: session.start) }
            }
        }
        .padding(.horizontal, 24).padding(.bottom, 16)
        .onAppear { session.refreshHistory() }
        .onChange(of: session.ready) { if $0 { session.refreshHistory() } }
        .alert("清空全部历史记录？", isPresented: $confirming) {
            Button("取消", role: .cancel) {}
            Button("清空历史", role: .destructive, action: session.clearHistory)
        } message: {
            Text("这会移除所有页面的历史记录，保留成品文件和未完成的任务。")
        }
    }
}
