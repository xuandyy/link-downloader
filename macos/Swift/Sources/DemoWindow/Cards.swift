import SwiftUI

struct ResultCard: View {
    let item: DemoItem
    @Binding var demo: Demo

    private var mountain: Bool { item.id == 0 }
    private var title: String {
        mountain ? "雪山来信｜划一叶小舟，去看雪山日出" : "海岸电车｜沿着海岸线开往落日的小电车"
    }

    private func formatLabel(_ format: DemoFormat) -> String {
        let details: String
        switch format {
        case .fullHD: details = mountain ? "5.1 Mbps · 301.6 MB" : "5.1 Mbps · 199.4 MB"
        case .hd: details = mountain ? "2.6 Mbps · 153.7 MB" : "2.6 Mbps · 102.4 MB"
        case .audio: details = mountain ? "128 kbps · 7.6 MB" : "128 kbps · 5.0 MB"
        }
        return "\(format.rawValue) · \(details)"
    }

    var body: some View {
        VStack(spacing: 12) {
            HStack(alignment: .top, spacing: 16) {
                DemoCover(id: item.id)
                    .frame(width: 176, height: 99)
                    .clipShape(RoundedRectangle(cornerRadius: 10))
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 6) {
                    Text(title)
                        .font(.system(size: 14, weight: .semibold))
                        .lineLimit(1)
                    metadata
                    Spacer(minLength: 6)
                    if item.phase == .ready {
                        actions
                    } else {
                        HStack {
                            Text(item.format?.rawValue ?? "")
                                .foregroundColor(.detail)
                            Spacer()
                            if item.phase.isActive && item.phase != .cancelling {
                                Button("取消") { demo.cancel(item.id) }
                                    .buttonStyle(DownloadButtonStyle())
                                    .help("请求停止这一项，等待模拟确认")
                                    .accessibilityLabel("取消\(title)")
                            } else if item.phase == .finished(.failed) {
                                Button("模拟重试") { demo.retry(item.id) }
                                    .buttonStyle(DownloadButtonStyle())
                                    .help("按原格式再次模拟，这次演示完整完成")
                            }
                        }
                        .frame(height: 32)
                    }
                }
                .frame(maxWidth: .infinity, minHeight: 99, alignment: .topLeading)
            }
            status
        }
        .padding(14)
        .background(Color.surface, in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(Color.line))
    }

    private var metadata: some View {
        HStack(spacing: 6) {
            HStack(spacing: 4) {
                Circle().fill(mountain ? Color(0xff0033, 0xff0033) : Color(0xfb7299, 0xfb7299))
                    .frame(width: 6, height: 6)
                Text(mountain ? "YouTube" : "B站")
            }
            .padding(.horizontal, 8).frame(height: 22)
            .overlay(Capsule().strokeBorder(Color.outline))
            if !mountain { tag("弹幕", color: .clay) }
            HStack(spacing: 6) {
                Image(systemName: "bubble.left").foregroundColor(.hint)
                Text(mountain ? "评论 826" : "评论 351")
            }
            .padding(.horizontal, 10).frame(height: 24)
            .overlay(Capsule().strokeBorder(Color.outline))
            if mountain { tag("字幕 简中/英文", color: .info) }
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 6) {
                    HStack(spacing: 5) {
                        Image(systemName: "list.bullet")
                        Text(mountain ? "频道视频 · 选集" : "合集 2/6 · 选集")
                    }
                    .padding(.horizontal, 10).frame(height: 24)
                    .overlay(Capsule().strokeBorder(Color.outline))
                    attribution
                }
                attribution
                Text(mountain ? "山野画室 · 08:16" : "橘子汽水 · 05:28").foregroundColor(.hint)
            }
        }
        .lineLimit(1)
        .font(.system(size: 12))
        .foregroundColor(.detail)
        .help("样例信息仅供展示，模拟模式不提供评论、字幕、弹幕和选集操作")
    }

    private var attribution: some View {
        Text(mountain ? "山野画室 · 08:16 · 最高 1080p" : "橘子汽水 · 05:28 · 最高 1080p")
            .foregroundColor(.hint)
    }

    private func tag(_ name: String, color: Color) -> some View {
        Text(name)
            .foregroundColor(color)
            .padding(.horizontal, 9).frame(height: 19)
            .background(color.opacity(0.12), in: RoundedRectangle(cornerRadius: 5))
    }

    private var actions: some View {
        HStack(spacing: 12) {
            Menu {
                Picker("选择格式", selection: Binding(
                    get: { item.format },
                    set: { demo.choose($0, for: item.id) }
                )) {
                    Text("选择格式").tag(nil as DemoFormat?)
                    ForEach(DemoFormat.allCases, id: \.self) { format in
                        Text(formatLabel(format)).tag(Optional(format))
                    }
                }
                .pickerStyle(.inline)
                .labelsHidden()
            } label: {
                HStack(spacing: 8) {
                    if let format = item.format {
                        ViewThatFits(in: .horizontal) {
                            Text(formatLabel(format))
                            Text(format.rawValue)
                        }
                    } else {
                        Text("选择格式").foregroundColor(.hint)
                    }
                    Spacer()
                    Image(systemName: "chevron.down").font(.system(size: 11, weight: .medium))
                        .foregroundColor(.hint)
                }
                .padding(.horizontal, 10)
                .frame(minWidth: 190, maxWidth: 380, minHeight: 32)
                .overlay(RoundedRectangle(cornerRadius: 7).strokeBorder(Color.outline))
                .contentShape(Rectangle())
                .contentShape(Rectangle())
            }
            .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden)
            .accessibilityLabel("为\(title)选择格式")
            .help("选择视频清晰度或仅音频")
            Spacer(minLength: 0)
            HStack(spacing: 20) {
                Image(systemName: "scissors")
                Image(systemName: "photo")
                Image(systemName: "ellipsis")
            }
            .font(.system(size: 14))
            .foregroundColor(.hint)
            .help("模拟模式不提供裁剪、保存封面或更多操作")
            Button {
                demo.start(item.id)
            } label: {
                Label("下载", systemImage: "arrow.down.to.line")
            }
            .buttonStyle(DownloadButtonStyle())
            .disabled(!item.canStart)
            .help("按所选格式开始这一项模拟下载")
            .accessibilityLabel("下载\(title)")
        }
    }

    @ViewBuilder
    private var status: some View {
        switch item.phase {
        case .ready:
            EmptyView()
        case .downloading(let percent):
            progress("正在下载", percent: percent, color: .brand)
        case .processing(let percent):
            progress("下载 100% · 正在处理", percent: percent, color: .info)
        case .cancelling:
            message("取消中 · 正在等待停止确认", "clock", .detail)
        case .cancelled:
            message("已取消 · 模拟任务已停止", "xmark.circle", .detail)
        case .finished(.complete):
            message("模拟完成 · 内容完整", "checkmark.circle", Color(0x3f7a2e, 0x8cc26a))
        case .finished(.repaired):
            message("模拟完成 · 已补齐全部片段，内容完整", "checkmark.circle", Color(0x3f7a2e, 0x8cc26a))
        case .finished(.partial):
            message("模拟完成 · 内容不完整，跳过 2 个中间片段，约 8 秒", "exclamationmark.triangle", Color(0x9a6a12, 0xdcaa4f))
        case .finished(.failed):
            message("模拟失败 · 媒体片段损坏，无法完成处理", "xmark.circle", Color(0xc0392f, 0xeb6263))
        case .finished(.unknown):
            message("结果未知 · 未收到确认，请先核对结果。不会自动重试。", "questionmark.circle", .info)
        }
    }

    private func progress(_ stage: String, percent: Int, color: Color) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("\(stage) \(percent)%").monospacedDigit()
            GeometryReader { size in
                Capsule().fill(Color(0xe7e6e1, 0x2c2c2c))
                Capsule().fill(color).frame(width: size.size.width * CGFloat(percent) / 100)
            }
            .frame(height: 5)
        }
        .accessibilityElement(children: .combine)
    }

    private func message(_ text: String, _ icon: String, _ color: Color) -> some View {
        Label(text, systemImage: icon)
            .foregroundColor(color)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.top, 10)
            .overlay(alignment: .top) { Color.line.frame(height: 1) }
    }
}
