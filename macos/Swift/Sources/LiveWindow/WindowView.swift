import SwiftUI
import LiveSession

struct WindowView: View {
    @ObservedObject var session: WindowSession
    @ObservedObject var navigation: Navigation
    @State private var showAccounts = false
    @State private var sidebarVisible = true

    private var home: Bool { !navigation.history && !navigation.downloads && session.cards.isEmpty && session.videoList == nil }
    private var busy: Bool { session.parsing || !session.ready }

    var body: some View {
        HStack(spacing: 0) {
            if sidebarVisible {
                sidebar.frame(width: 236).background(Color.side)
                Color.line.frame(width: 1)
            }
            VStack(spacing: 0) {
                if navigation.history {
                    HistoryView(session: session, back: navigation.leaveHistory)
                } else {
                    header
                }
                if home {
                    Spacer()
                    HStack(spacing: 11) {
                        Spark().frame(width: 44, height: 44)
                        Text("今天想下载点什么？").font(.system(size: 30, weight: .medium))
                    }
                    .padding(.bottom, 12)
                } else {
                    if !navigation.history {
                        if session.videoList?.presented == true && !navigation.downloads {
                            VideosView(session: session).id(session.videoList?.handle)
                        } else { items }
                    }
                }
                if !navigation.history { composer }
                if home { Spacer() }
            }
        }
        .font(.system(size: 13))
        .foregroundColor(.ink)
        .buttonStyle(.plain)
        .background(Color.page)
        .sheet(isPresented: $showAccounts) {
            AccountsView(session: session) {
                navigation.focusInput()
                session.openMyVideos()
            }
        }
        .sheet(isPresented: $navigation.settings) {
            SettingsView(session: session)
        }
        .onChange(of: session.duplicate?.id) { _ in
            if let task = session.duplicate { askAboutDuplicate(task) }
        }
    }

    private var header: some View {
        VStack(spacing: 6) {
            HStack(spacing: 12) {
                if !sidebarVisible { sidebarToggle }
                if !home {
                    Text(navigation.downloads ? "下载" : "解析结果").font(.system(size: 15, weight: .semibold))
                    Text(navigation.downloads ? "\(session.tasks.count) 个任务" : "\(session.cards.count) 项")
                        .foregroundColor(.hint)
                }
                Spacer()
                if navigation.downloads {
                    Button("返回解析结果") { navigation.downloads = false }.foregroundColor(.detail)
                } else if !home && session.videoList?.presented != true {
                    Button { session.clear() } label: {
                        Image(systemName: "trash").frame(width: 30, height: 30).contentShape(Rectangle())
                    }
                    .help("清空解析结果，下载任务与文件会保留")
                    .accessibilityLabel("清空解析结果")
                    Button(action: session.downloadAll) {
                        Label("全部下载", systemImage: "arrow.down.to.line")
                    }
                    .buttonStyle(DownloadButtonStyle())
                    .disabled(!session.ready || session.savingSettings)
                    .help("按各卡当前选择下载，跳过已提交或需要单独处理的项目")
                }
            }
            .frame(height: 44)
            if !home && !navigation.downloads && !session.batchSummary.isEmpty {
                Text(session.batchSummary).foregroundColor(.detail).font(.callout)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.bottom, 6)
            }
        }
        .padding(.horizontal, 24)
    }

    private var items: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(spacing: 12) {
                    if navigation.downloads {
                        if !session.jobsError.isEmpty {
                            Text(session.jobsError)
                            Button("重新加载", action: session.refreshJobs)
                        }
                        ForEach(session.tasks) { task in
                            TaskRow(task: task, session: session, showTitle: true).cardSurface()
                                .overlay {
                                    if navigation.selectedTask == task.id {
                                        RoundedRectangle(cornerRadius: 16).strokeBorder(Color.brand, lineWidth: 2)
                                            .allowsHitTesting(false)
                                    }
                                }
                        }
                        if session.loadingJobs {
                            ProgressView("正在读取任务…")
                        } else if session.hasMoreJobs {
                            Button("加载更多任务", action: session.loadMoreJobs).buttonStyle(DownloadButtonStyle())
                        }
                    } else {
                        if let list = session.videoList {
                            HStack {
                                Label(list.title, systemImage: "list.bullet.rectangle").lineLimit(1)
                                Spacer()
                                Text("已读 \(list.entries.count) · 已选 \(list.selected.count)").foregroundColor(.detail)
                                Button("选择视频", action: session.showVideos).buttonStyle(DownloadButtonStyle())
                            }.padding(16).cardSurface()
                        }
                        if let batch = session.videoBatch { VideoProgress(session: session, batch: batch) }
                        ForEach(session.cards) { card in
                            MediaCard(card: card, session: session)
                        }
                    }
                }
                .frame(maxWidth: 860)
                .padding(.horizontal, 24).padding(.vertical, 8)
                .frame(maxWidth: .infinity)
            }
            .overlay {
                if navigation.downloads && session.tasks.isEmpty && session.jobsError.isEmpty && !session.loadingJobs && session.ready {
                    VStack(spacing: 14) {
                        Image(systemName: "arrow.down.to.line").font(.system(size: 28))
                        Text("还没有下载任务")
                        Button("解析新链接", action: navigation.focusInput)
                            .buttonStyle(DownloadButtonStyle())
                    }.foregroundColor(.hint)
                }
            }
            .onReceive(session.$focusCard) { id in
                guard !navigation.downloads, let id else { return }
                DispatchQueue.main.async { proxy.scrollTo(id, anchor: .top) }
            }
            .onReceive(navigation.$selectedTask) { id in
                guard navigation.downloads, let id else { return }
                DispatchQueue.main.async { proxy.scrollTo(id, anchor: .top) }
            }
        }
    }

    private var sidebar: some View {
        VStack(spacing: 4) {
            HStack(spacing: 8) {
                Spark().frame(width: 22, height: 22)
                Text("链接解析下载器").font(.system(size: 16, weight: .medium))
                Spacer()
                sidebarToggle
            }
            .frame(height: 44).padding(.horizontal, 8).padding(.bottom, 5)
            navigationButton(false)
            navigationButton(true)
            Button(action: navigation.showHistory) {
                HStack(spacing: 10) {
                    Image(systemName: "clock.arrow.circlepath").frame(width: 20)
                    Text("历史")
                    Spacer()
                }.padding(.horizontal, 10).frame(height: 36)
                    .background(navigation.history ? Color(0xefeeea, 0x404040) : .clear,
                                in: RoundedRectangle(cornerRadius: 8))
                    .contentShape(Rectangle())
            }.help("查看已交付记录 ⌘Y")
            if !session.tasks.isEmpty {
                Text("最近任务").font(.callout).foregroundColor(.hint)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.leading, 10).padding(.top, 22).padding(.bottom, 4)
                ScrollView {
                    VStack(spacing: 2) {
                        ForEach(session.tasks.prefix(12)) { task in
                            Button {
                                navigation.downloads = true
                                navigation.selectedTask = nil
                                navigation.selectedTask = task.id
                            } label: {
                                HStack(spacing: 9) {
                                    Image(systemName: task.status.icon).foregroundColor(task.status.color)
                                        .frame(width: 18)
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(task.title).truncationMode(.middle)
                                        Text(task.label).font(.caption).foregroundColor(.hint)
                                    }.lineLimit(1)
                                    Spacer()
                                }
                                .padding(8).contentShape(Rectangle())
                            }
                            .help(task.title + " · " + task.label)
                        }
                    }
                }
            }
            Spacer(minLength: 12)
            Button {
                navigation.focusInput()
                session.openMyVideos()
            } label: {
                Label("我的 B 站收藏夹", systemImage: "star")
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(10).contentShape(Rectangle())
            }.disabled(busy)
            Button { showAccounts = true } label: {
                Label("网站账号", systemImage: session.accountsUnlocked ? "person.crop.circle" : "lock.circle")
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(10).contentShape(Rectangle())
            }
            .help("登录网站、复查权限或清除本机登录")
            Button { navigation.settings = true } label: {
                Label("设置", systemImage: "gearshape")
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(10).contentShape(Rectangle())
            }.help("设置 ⌘,")
            Button(action: session.openDirectory) {
                Label("打开下载文件夹", systemImage: "folder")
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(10).contentShape(Rectangle())
            }
            .padding(.bottom, 6)
            .help(session.directory.path)
        }
        .padding(.horizontal, 10)
    }

    private var sidebarToggle: some View {
        let label = sidebarVisible ? "收起侧边栏" : "展开侧边栏"
        return Button { sidebarVisible.toggle() } label: {
            Image(systemName: "sidebar.left").font(.system(size: 15))
                .foregroundColor(.hint).frame(width: 28, height: 28).contentShape(Rectangle())
        }
        .help(label).accessibilityLabel(label)
    }

    private func navigationButton(_ downloads: Bool) -> some View {
        let selected = !navigation.history && navigation.downloads == downloads
        return Button {
            if downloads { navigation.downloads = true }
            else { navigation.focusInput() }
        } label: {
            HStack(spacing: 10) {
                Image(systemName: downloads ? "arrow.down.to.line" : "plus")
                    .font(.system(size: downloads ? 15 : 12, weight: .medium))
                    .foregroundColor(downloads ? .detail : .white)
                    .frame(width: 20, height: 20)
                    .background(downloads ? Color.clear : .clay, in: Circle())
                Text(downloads ? "下载" : "解析新链接")
                Spacer()
                if downloads && session.activeCount > 0 {
                    Text("\(session.activeCount)").foregroundColor(.hint)
                }
            }
            .padding(.horizontal, 10)
            .frame(height: 36)
            .background(selected ? Color(0xefeeea, 0x404040) : .clear, in: RoundedRectangle(cornerRadius: 8))
            .contentShape(Rectangle())
        }
        .accessibilityAddTraits(selected ? .isSelected : [])
        .help(downloads ? "查看下载任务 ⌘J" : "前往输入框 ⌘L")
    }

    private func submit() {
        guard !busy else { return }
        navigation.downloads = false
        session.parse()
    }

    private var composer: some View {
        VStack(spacing: 12) {
            if !session.notice.isEmpty || session.disconnected {
                HStack {
                    if busy && !session.disconnected { ProgressView().controlSize(.small) }
                    Text(session.notice).foregroundColor(.detail)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer()
                    if session.disconnected {
                        Button("重启引擎", action: session.start).buttonStyle(DownloadButtonStyle())
                    }
                }
                .padding(.horizontal, 12)
            }
            VStack(spacing: 8) {
                LinkInput(text: $session.input, navigation: navigation, submit: submit)
                    .overlay(alignment: .topLeading) {
                        if session.input.isEmpty {
                            Text("粘贴视频链接、B 站列表、分享文案或 BV 号…")
                                .foregroundColor(.hint).font(.system(size: 15)).allowsHitTesting(false)
                        }
                    }
                    .frame(height: home ? 68 : 46)
                HStack {
                    Text("回车解析 · Shift + 回车换行").foregroundColor(.hint).font(.callout)
                    Spacer()
                    if session.accountsUnlocked {
                        Toggle("使用登录", isOn: $session.useLogin).toggleStyle(.checkbox)
                            .disabled(session.parsing)
                            .help("仅解析所属站点时使用。关闭后重新解析可对照匿名结果。")
                    }
                    if session.supportsSubtitles {
                        Toggle("外挂字幕", isOn: $session.saveSubtitles)
                            .toggleStyle(.checkbox)
                            .help("新视频任务另存 SRT，优先中文和原语言。仅音频不下载字幕。")
                    }
                    Button(action: submit) {
                        HStack(spacing: 9) {
                            Text(session.parsing ? "解析中" : "解析")
                            Image(systemName: "arrow.up").font(.system(size: 16, weight: .semibold))
                                .foregroundColor(.white)
                                .frame(width: 34, height: 34)
                                .background(Color.clay, in: RoundedRectangle(cornerRadius: 9))
                        }
                        .contentShape(Rectangle())
                    }
                    .disabled(busy)
                }
            }
            .padding(16)
            .background {
                RoundedRectangle(cornerRadius: 20)
                    .fill(Color(0xffffff, 0x222222))
                    .shadow(color: .black.opacity(0.11), radius: 5, y: 3)
            }
            .overlay(RoundedRectangle(cornerRadius: 20).strokeBorder(Color.line))

            HStack {
                Button(action: session.openDirectory) {
                    Label(session.directory.path, systemImage: "folder")
                        .lineLimit(1).truncationMode(.middle)
                }
                .help("打开 " + session.directory.path)
                Spacer()
                Button("更换目录…") { chooseFolder(session.changeDirectory) }
                    .disabled(!session.ready || session.savingSettings)
                    .help("更改默认位置，仅影响之后新建的下载")
            }
            .foregroundColor(.detail).padding(.horizontal, 10)
        }
        .frame(maxWidth: home ? 700 : 860)
        .padding(.horizontal, 24).padding(.vertical, 16)
    }

    private func askAboutDuplicate(_ task: DownloadTask) {
        let alert = NSAlert()
        alert.messageText = "这个格式已经下载过了"
        alert.informativeText = task.title + "\n" + task.label + "\n" + task.message
        alert.addButton(withTitle: "打开已有文件")
        alert.addButton(withTitle: "再下载一份")
        alert.addButton(withTitle: "取消").keyEquivalent = "\u{1b}"
        guard let window = NSApp.keyWindow else { session.duplicate = nil; return }
        alert.beginSheetModal(for: window) { response in
            guard session.duplicate?.id == task.id else { return }
            switch response {
            case .alertFirstButtonReturn: session.open(task)
            case .alertSecondButtonReturn: session.anotherCopy()
            default: break
            }
            session.duplicate = nil
        }
    }
}

@MainActor
func chooseFolder(retry: Bool = false, _ select: @escaping (URL) -> Void) {
    guard let window = NSApp.keyWindow else { return }
    let panel = NSOpenPanel()
    panel.canChooseDirectories = true
    panel.canChooseFiles = false
    panel.canCreateDirectories = true
    panel.prompt = retry ? "在这里重试" : "选择目录"
    panel.message = retry ? "仅本次重试改用所选目录。" : "设为默认保存位置，已提交的任务仍保存到原目录。"
    panel.beginSheetModal(for: window) { response in
        if response == .OK, let url = panel.url { select(url) }
    }
}
