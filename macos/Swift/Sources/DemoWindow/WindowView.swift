import SwiftUI

// 对应 app/theme.py 的 LIGHT 和 DARK。系统外观变化时重新取色。
extension Color {
    init(_ light: Int, _ dark: Int) {
        self.init(nsColor: NSColor(name: nil) { appearance in
            let rgb = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? dark : light
            return NSColor(srgbRed: CGFloat(rgb >> 16) / 255,
                           green: CGFloat((rgb >> 8) & 255) / 255,
                           blue: CGFloat(rgb & 255) / 255, alpha: 1)
        })
    }

    static let page = Color(0xfcfcfb, 0x191919)
    static let side = Color(0xfafaf9, 0x1f1f1f)
    static let surface = Color(0xffffff, 0x1f1f1f)
    static let ink = Color(0x131313, 0xf9f9f7)
    static let detail = Color(0x383835, 0xc3c2b7)
    static let hint = Color(0x7b7974, 0x97958d)
    static let line = Color.ink.opacity(0.11)
    static let outline = Color.ink.opacity(0.20)
    static let clay = Color(0xc6613f, 0xc6613f)
    static let brand = Color(0xd97757, 0xd97757)
    static let info = Color(0x256abf, 0x5598e7)
}

struct DownloadButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 13, weight: .medium))
            .foregroundColor(Color(0xf9f9f7, 0x131313))
            .padding(.horizontal, 15)
            .frame(height: 31)
            .background(Color.ink, in: RoundedRectangle(cornerRadius: 8))
            .opacity(enabled ? (configuration.isPressed ? 0.75 : 1) : 0.28)
    }
}

struct WindowView: View {
    @Binding var demo: Demo
    @State private var showingDownloads = false
    @State private var sidebarVisible = true
    @State private var pair = true

    private var downloads: [DemoItem] { demo.items.filter { $0.phase != .ready } }
    private var visibleItems: [DemoItem] { showingDownloads ? downloads : demo.items }

    var body: some View {
        HStack(spacing: 0) {
            if sidebarVisible {
                sidebar.frame(width: 259).background(Color.side)
                Color.line.frame(width: 1)
            }
            VStack(spacing: 0) {
                header
                ScrollView {
                    VStack(spacing: 12) {
                        ForEach(visibleItems) { item in
                            ResultCard(item: item, demo: $demo)
                        }
                    }
                    .frame(maxWidth: 860)
                    .padding(.horizontal, 24)
                    .padding(.vertical, 8)
                    .frame(maxWidth: .infinity)
                }
                .overlay {
                    if showingDownloads && downloads.isEmpty {
                        VStack(spacing: 14) {
                            Image(systemName: "arrow.down.to.line").font(.system(size: 28))
                            Text("还没有模拟下载任务")
                            Button("返回解析结果") { showingDownloads = false }
                                .buttonStyle(DownloadButtonStyle())
                        }
                        .foregroundColor(.hint)
                    }
                }
                composer
            }
        }
        .font(.system(size: 13))
        .foregroundColor(.ink)
        .buttonStyle(.plain)
        .background(Color.page)
    }

    private var header: some View {
        HStack(spacing: 10) {
            if !sidebarVisible { sidebarToggle }
            Text(showingDownloads ? "下载" : "解析结果").font(.system(size: 14, weight: .semibold))
            Text(showingDownloads ? "\(downloads.count) 个任务" : "\(demo.items.count) / \(demo.items.count) 个视频")
                .font(.system(size: 12)).foregroundColor(.hint)
            Text("模拟模式 · 不联网，不生成文件")
                .font(.system(size: 12, weight: .medium))
                .foregroundColor(Color(0xaa4829, 0xf1ac92))
                .padding(.horizontal, 9).padding(.vertical, 4)
                .background(Color.brand.opacity(0.13), in: Capsule())
            Spacer()
            if showingDownloads {
                Button("返回解析结果") { showingDownloads = false }
                    .buttonStyle(DownloadButtonStyle())
            } else {
                Image(systemName: "trash").foregroundColor(.hint).frame(width: 26)
                    .help("模拟模式不提供删除。重新解析可更换样例。")
                Button {
                    demo.start()
                } label: {
                    Label("全部下载", systemImage: "arrow.down.to.line")
                }
                .buttonStyle(DownloadButtonStyle())
                .disabled(!demo.canStart)
                .help("选好所有格式后，一起开始模拟下载")
            }
        }
        .padding(.horizontal, 24)
        .frame(height: 40)
    }

    private var sidebarToggle: some View {
        Button { sidebarVisible.toggle() } label: {
            Image(systemName: "sidebar.left").font(.system(size: 15))
                .foregroundColor(.hint).frame(width: 26, height: 28)
        }
        .help(sidebarVisible ? "收起侧边栏" : "展开侧边栏")
        .accessibilityLabel(sidebarVisible ? "收起侧边栏" : "展开侧边栏")
    }

    private var sidebar: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                DemoLogo().frame(width: 20, height: 20)
                Text("链接解析下载器").font(.system(size: 17))
                Spacer()
                sidebarToggle
            }
            .frame(height: 38).padding(.horizontal, 18)
            ScrollView {
                VStack(spacing: 2) {
                    navigation("解析新链接", icon: "plus", downloads: false)
                    unavailable("搜索", "magnifyingglass")
                    navigation("下载", icon: "arrow.down.to.line", downloads: true)
                    unavailable("历史记录", "clock")
                    section("视频分区")
                    unavailable("B站", "tv")
                    unavailable("X", "xmark")
                    unavailable("YouTube", "play.rectangle.fill")
                    unavailable("抖音", "music.note")
                    unavailable("快手", "video")
                    unavailable("视频号", "infinity")
                    section("网盘分区")
                    unavailable("百度网盘", "circle.grid.2x2")
                    unavailable("夸克网盘", "cloud")
                    unavailable("123云盘", "123.rectangle.fill")
                    unavailable("Mega", "m.circle.fill")
                    unavailable("Telegram", "paperplane.circle.fill")
                    unavailable("BT 种子", "link")
                    unavailable("PikPak", "shippingbox.fill")
                    section("最近下载", add: false)
                    Text("模拟模式不保留下载记录")
                        .font(.system(size: 12)).foregroundColor(.hint)
                        .frame(maxWidth: .infinity, alignment: .leading).padding(.leading, 10)
                }
                .padding(.horizontal, 10).padding(.vertical, 6)
            }
            HStack(spacing: 10) {
                Image(systemName: "person").foregroundColor(.white)
                    .frame(width: 32, height: 32).background(Color.clay, in: Circle())
                VStack(alignment: .leading, spacing: 3) {
                    Text("链接解析下载器").fontWeight(.semibold)
                    Text("未登录 B站 · 设置与更多").foregroundColor(.hint).font(.system(size: 12))
                }
                Spacer()
                Image(systemName: "chevron.down").foregroundColor(.hint).font(.system(size: 10))
            }
            .padding(18)
            .help("模拟模式不提供登录和设置")
        }
    }

    private func navigation(_ name: String, icon: String, downloads: Bool) -> some View {
        let selected = showingDownloads == downloads
        return Button { showingDownloads = downloads } label: {
            HStack(spacing: 10) {
                Image(systemName: icon)
                    .font(.system(size: downloads ? 15 : 12, weight: .medium))
                    .foregroundColor(downloads ? .detail : .white)
                    .frame(width: 20, height: 20)
                    .background(downloads ? Color.clear : .clay, in: Circle())
                Text(name)
                Spacer()
                if downloads && !self.downloads.isEmpty {
                    Text("\(self.downloads.count)").foregroundColor(.hint)
                }
            }
            .padding(.horizontal, 9)
            .frame(height: 36)
            .background(selected ? Color(0xefeeea, 0x404040) : .clear, in: RoundedRectangle(cornerRadius: 8))
            .contentShape(Rectangle())
        }
        .accessibilityAddTraits(selected ? .isSelected : [])
        .help(downloads ? "查看本轮模拟下载" : "查看解析结果或选择内置样例")
    }

    private func unavailable(_ name: String, _ icon: String) -> some View {
        HStack(spacing: 10) {
            Image(systemName: icon).font(.system(size: 15)).frame(width: 20)
            Text(name)
        }
        .frame(maxWidth: .infinity, minHeight: 33, alignment: .leading)
        .padding(.leading, 9)
        .foregroundColor(.hint)
        .help("模拟模式不提供\(name)")
    }

    private func section(_ title: String, add: Bool = true) -> some View {
        HStack(spacing: 4) {
            Text(title)
            Image(systemName: "chevron.down").font(.system(size: 9))
            Spacer()
            if add { Image(systemName: "plus") }
        }
        .padding(.horizontal, 10).padding(.top, 12).frame(height: 42)
        .foregroundColor(.hint)
        .help("模拟模式不提供\(title)")
    }

    private var composer: some View {
        VStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 15) {
                HStack {
                    Menu {
                        Picker("内置样例", selection: $pair) {
                            Text("单项 · 雪山来信").tag(false)
                            Text("双项 · 雪山来信、海岸电车").tag(true)
                        }
                        .pickerStyle(.inline)
                        .labelsHidden()
                    } label: {
                        HStack(spacing: 8) {
                            Text("内置样例").foregroundColor(.hint)
                            Text(pair ? "双项 · 雪山来信、海岸电车" : "单项 · 雪山来信")
                            Image(systemName: "chevron.down").font(.system(size: 10))
                        }
                        .font(.system(size: 14))
                        .frame(height: 22)
                        .contentShape(Rectangle())
                    }
                    .disabled(demo.hasActive)
                    .help("选择样例后，点击右下方箭头重新模拟解析")
                    Spacer()
                    if !demo.hasActive && (!downloads.isEmpty || demo.items.count != (pair ? 2 : 1)) {
                        Text("点「模拟解析」重新开始")
                            .font(.system(size: 12))
                            .foregroundColor(.hint)
                    }
                }
                HStack(spacing: 8) {
                    Menu {
                        Picker("模拟结果", selection: $demo.outcome) {
                            ForEach(DemoOutcome.allCases, id: \.self) { result in
                                Text(result.rawValue).tag(result)
                            }
                        }
                        .pickerStyle(.inline)
                        .labelsHidden()
                    } label: {
                        HStack(spacing: 6) {
                            Image(systemName: "film")
                            Text("下次模拟结果 · \(demo.outcome.rawValue)")
                            Image(systemName: "chevron.down").font(.system(size: 10))
                        }
                        .padding(.horizontal, 12).frame(height: 32)
                        .background(Color.brand.opacity(0.12), in: Capsule())
                        .overlay(Capsule().strokeBorder(Color.brand.opacity(0.45)))
                        .foregroundColor(Color(0xb35534, 0xf1ac92))
                    }
                    .disabled(demo.hasActive)
                    .help("为接下来开始的模拟下载选择结果，已结束的任务保持原样")
                    Button {
                        demo.disconnect()
                    } label: {
                        Label("模拟断连", systemImage: "wifi.slash")
                            .padding(.horizontal, 12).frame(height: 32)
                            .overlay(Capsule().strokeBorder(Color.outline))
                            .contentShape(Capsule())
                    }
                    .disabled(!demo.hasActive)
                    .help("仅将尚未确认的活动任务标为结果未知")
                    Spacer()
                    Button {
                        demo.parse(pair: pair)
                        showingDownloads = false
                    } label: {
                        HStack(spacing: 10) {
                            Text("模拟解析").foregroundColor(.detail)
                            Image(systemName: "arrow.up").font(.system(size: 15, weight: .semibold))
                                .foregroundColor(.white)
                                .frame(width: 32, height: 32)
                                .background(Color.clay, in: RoundedRectangle(cornerRadius: 9))
                        }
                        .contentShape(Rectangle())
                    }
                    .disabled(demo.hasActive)
                    .help("用所选样例替换本轮结果并重新选择格式")
                }
            }
            .menuStyle(.button).menuIndicator(.hidden)
            .padding(14)
            .background {
                RoundedRectangle(cornerRadius: 20)
                    .fill(Color(0xffffff, 0x222222))
                    .shadow(color: .black.opacity(0.12), radius: 4, y: 3)
            }
            .overlay(RoundedRectangle(cornerRadius: 20).strokeBorder(Color.line))
            HStack {
                Label("下载", systemImage: "folder")
                Image(systemName: "chevron.down").font(.system(size: 10))
                Spacer()
                Text("清晰度：逐个选择")
                Image(systemName: "chevron.down").font(.system(size: 10))
            }
            .foregroundColor(.hint)
            .padding(.horizontal, 12)
            .help("模拟模式不写入文件，请在卡片上逐个选择格式")
        }
        .frame(maxWidth: 860)
        .padding(.horizontal, 24)
        .padding(.vertical, 16)
    }
}
