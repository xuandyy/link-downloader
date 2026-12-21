import LiveSession
import SwiftUI

extension AccountSite {
    var title: String {
        switch self {
        case .bilibili: return "哔哩哔哩"
        case .douyin: return "抖音"
        case .xiaohongshu: return "小红书"
        case .x: return "X"
        }
    }
}

private extension AccountStatus {
    func label(for site: AccountSite) -> String {
        switch self {
        case .signedOut: return "未登录"
        case .pending:
            switch site {
            case .douyin, .x: return "已保存（该站不支持在线复查）"
            case .bilibili, .xiaohongshu: return "已保存，待验证"
            }
        case .valid: return "登录有效"
        case .expired: return "登录已失效"
        case .unavailable: return "暂不可用，请稍后复查"
        case .clearFailed: return "本机有残留，已停用"
        case .clearUnrecorded: return "无法记录撤销，重启前请重试清除"
        }
    }
}

private struct ActiveWebLogin: Identifiable {
    let id = UUID()
    let site: AccountSite
    let login: WebLogin
}

@MainActor
struct AccountsView: View {
    @Environment(\.dismiss) private var dismiss
    @ObservedObject var session: WindowSession
    @State private var state = VaultLockState.unavailable
    @State private var phrase = ""
    @State private var confirmation = ""
    @State private var message = ""
    @State private var busy = false
    @State private var reset = false
    @State private var preview: CookiePreview?
    @State private var selected = Set<AccountSite>()
    @State private var biliExpiry: Date?
    @State private var biliSoon = false
    @State private var sources: [AccountSite: LoginSource] = [:]
    @State private var browserNames: [AccountSite: String] = [:]
    @State private var browserRefreshes: [AccountSite: Date] = [:]
    @State private var browserSuspended: [AccountSite: Bool] = [:]
    @State private var code: LoginCode?
    @State private var activeWebLogin: ActiveWebLogin?
    private var accounts: SiteAccounts { session.accounts }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Label("网站账号", systemImage: "person.crop.circle").font(.title2.bold())
                Spacer()
                if busy { ProgressView().controlSize(.small) }
                Button("完成") { dismiss() }.disabled(busy || code != nil || preview != nil)
            }
            if let code {
                CodeView(code: code) { endCode() }
            } else {
                if let preview { importPreview(preview).disabled(busy) }
                else { content.disabled(busy) }
            }
            if !message.isEmpty { Text(message).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
        }
        .padding(24).frame(width: 580)
        .task { await refresh() }
        .onChange(of: session.ready) { ready in
            if !ready {
                code?.cancel()
                code = nil
                if let active = activeWebLogin {
                    activeWebLogin = nil
                    Task { await active.login.cancel() }
                }
                preview = nil
                dismiss()
            }
        }
        .onDisappear {
            code?.cancel()
            phrase = ""
            confirmation = ""
            if let preview { Task { await accounts.cancel(preview) } }
        }
        .sheet(item: $activeWebLogin) { active in
            SiteLoginView(login: active.login, site: active.site) { change in
                activeWebLogin = nil
                message = change == nil ? "已取消，原登录不变。可点清除按钮移除独立浏览器中的本站登录。" :
                    change == .saved ? "已保存，请查看当前状态。" : "未保存，请重试或手动导入。"
                Task { await refresh() }
            }
        }
        .alert("清除全部本机登录和专用口令？", isPresented: $reset) {
            Button("保留", role: .cancel) {}
            Button("清除并重设", role: .destructive) { perform { try await accounts.reset() } }
        } message: {
            Text("这会清除所有站点在本机的登录和独立浏览器配置，无法恢复。任务、历史与成品会保留，原登录任务可能需要重新建立。")
        }
    }

    @ViewBuilder private var content: some View {
        if !session.ready || !session.supportsGrants {
            Text("当前引擎无法使用账号。请等待启动或换用完整应用，仍可匿名下载。")
        } else if state == .unlocked {
            Text("已解锁 · 仅在本机使用。锁定或退出会停止相关任务后续使用这份登录。")
                .foregroundStyle(.secondary)
            ForEach(AccountSite.allCases, id: \.self) { site in
                Divider()
                row(site)
            }
            Divider()
            HStack {
                Button("导入 Cookie 文件…", action: chooseFile)
                Button("锁定账号") { perform { await accounts.lock() } }
                Spacer()
                Button("清除全部登录…", role: .destructive) { reset = true }
            }
        } else if state == .unavailable {
            Text("登录资料目录暂时不可用。请检查位置与权限，仍可匿名下载。")
        } else {
            Text(state == .empty ? "设置应用专用口令" : "解锁本机登录").font(.headline)
            Text("如果只下载公开内容，可以直接关闭。换包或重开后需再次解锁。请只在可信版本输入口令，忘记后只能清除登录并重新登录。")
                .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if state == .damaged {
                Text("资料已改变或损坏。请保留原文件并先核对，不会自动覆盖。")
            } else {
                SecureField("专用口令", text: $phrase)
                if state == .empty {
                    SecureField("再次输入专用口令", text: $confirmation)
                    Text("至少 12 个字符，建议用一段独有的长短语。请勿使用网站密码。").font(.callout)
                }
            }
            HStack {
                if state != .empty { Button("忘记口令，清除登录…") { reset = true } }
                Spacer()
                if state != .damaged {
                    Button(state == .empty ? "设置并解锁" : "解锁", action: unlock)
                        .keyboardShortcut(.defaultAction)
                        .disabled(phrase.isEmpty || (state == .empty && confirmation.isEmpty))
                }
            }
        }
    }

    private func biliModeLabel(_ source: LoginSource?) -> String? {
        switch source {
        case .biliTv: return "电视端长效登录"
        case .biliWeb: return "网页扫码（自动续期）"
        case .imported: return "手动导入"
        case .chrome, nil: return nil
        }
    }

    private func row(_ site: AccountSite) -> some View {
        let status = session.accountStates[site] ?? .signedOut
        let retry = status == .clearFailed || status == .clearUnrecorded
        let source = sources[site]
        return HStack(alignment: .center, spacing: 8) {
            VStack(alignment: .leading, spacing: 4) {
                Text(site.title).font(.headline)
                Text(status.label(for: site)).font(.callout).foregroundStyle(.secondary)
                if site == .bilibili && (status == .valid || status == .pending || (biliExpiry != nil && status == .unavailable)) {
                    let expiryText = biliExpiry.map { "标注到期 " + $0.formatted(date: .numeric, time: .shortened) } ?? "未注明到期时间"
                    let caption = biliModeLabel(source).map { "\($0) · \(expiryText)" } ?? expiryText
                    Text(caption)
                        .font(.caption)
                        .foregroundStyle(biliSoon ? .orange : .secondary)
                        .help("登录可能提前失效，可点「复查」。网页扫码和电视端长效登录支持后台核验与续期。")
                    if biliSoon {
                        Text("即将到期，建议点击复查或重新扫码")
                            .font(.caption)
                            .foregroundStyle(.orange)
                    }
                } else if site != .bilibili && (status == .valid || status == .pending || status == .unavailable) && !retry {
                    if source == .chrome {
                        let name = browserNames[site] ?? "Chrome"
                        if browserSuspended[site] == true {
                            Text("\(name) 登录 · 已暂停自动刷新，重新确认网页登录后恢复")
                                .font(.caption)
                                .foregroundStyle(.orange)
                        } else {
                            let refreshText = browserRefreshes[site].map {
                                " · 上次刷新 " + $0.formatted(date: .omitted, time: .shortened)
                            } ?? ""
                            Text("\(name) 登录 · 每 20 分钟自动刷新\(refreshText)")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    } else if source == .imported {
                        Text("手动导入")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
            }
            Spacer()
            if status != .signedOut && !retry {
                Button("复查") {
                    perform {
                        let checked = await accounts.recheck(site)
                        if checked == .clearUnrecorded {
                            message = "无法保存失效状态，重启后原登录可能恢复。请检查写入权限并重试清除。"
                        } else if checked == .clearFailed {
                            message = "登录状态已改变，原资料已停用。请重试清除后重新登录。"
                        } else if checked == .pending { message = "本站暂不支持在线核实，解析时按实际权限判断。" }
                    }
                }
            }
            if !retry {
                if site == .bilibili {
                    Button("电视端扫码") { startCode(.tv) }
                        .buttonStyle(.borderedProminent)
                    Button("网页扫码") { startCode(.web) }
                } else if site == .douyin || site == .xiaohongshu || site == .x {
                    Button("网页登录") {
                        if let login = session.makeWebLogin(site: site) {
                            message = ""
                            activeWebLogin = ActiveWebLogin(site: site, login: login)
                        } else {
                            message = "当前运行环境不支持浏览器登录，请使用「导入 Cookie 文件…」。"
                        }
                    }
                }
            }
            if status != .signedOut || site != .bilibili {
                Button(retry ? "重试清除" : status == .signedOut ? "清除网页登录" : "退出并清除") {
                    perform {
                        let result = await accounts.logout(site)
                        if result == .clearUnrecorded {
                            message = "本次已停用，但无法记住撤销。重启后原登录可能恢复，请先恢复写入权限并重试清除。"
                            return
                        }
                        message = result == .signedOut ? "已清除本站本机登录。" :
                            "本机清除未完成。请关闭登录窗口，确认曾用的浏览器仍安装且目录可写后重试。若无法恢复浏览器，可清除全部登录。"
                    }
                }
            }
        }
    }

    private func startCode(_ mode: BilibiliLoginMode) {
        message = ""
        let login = session.makeLoginCode(mode: mode)
        code = login
        login.start()
    }

    private func chooseFile() {
        perform {
            guard await accounts.lockState == .unlocked else { throw VaultAccessError.unavailable }
            let panel = NSOpenPanel()
            panel.title = "选择自行导出的 Netscape 格式 Cookie 文件"
            panel.prompt = "预览"
            panel.allowsMultipleSelection = false
            panel.canChooseDirectories = false
            panel.resolvesAliases = false
            guard await panel.begin() == .OK, session.ready, let file = panel.url else { return }
            do {
                selected.removeAll()
                preview = try await accounts.preview(file: file)
            } catch CookieImportError.noUsableAccounts {
                message = "没有可用的本站登录。请检查文件中的站点和登录有效期。"
            } catch CookieImportError.malformed {
                message = "无法识别文件格式，请选择 UTF-8 编码的 Netscape cookies.txt。"
            } catch { message = "无法读取文件，请确认已解锁且文件可用。" }
        }
    }

    private func importPreview(_ list: CookiePreview) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("选择要导入的站点").font(.headline)
            Text("只更新勾选的站点，保留原文件。日期来自文件，实际权限以网站为准。")
                .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            ForEach(list.sites, id: \.self) { site in
                Toggle(isOn: Binding(get: { selected.contains(site) }, set: { enabled in
                    if enabled { selected.insert(site) } else { selected.remove(site) }
                })) {
                    HStack {
                        Text(site.title)
                        Spacer()
                        Text(list.expires[site].map { "有效期至 " + $0.formatted() } ?? "未注明有效期")
                            .foregroundStyle(.secondary)
                    }
                }
            }
            HStack {
                Button("取消") {
                    perform {
                        await accounts.cancel(list)
                        preview = nil
                        message = "已取消，原文件和登录未更改。"
                    }
                }
                Spacer()
                Button("确认导入") {
                    perform {
                        let changes = await accounts.confirm(list, sites: selected)
                        message = list.sites.compactMap { site -> String? in
                            guard let result = changes[site] else { return nil }
                            switch result {
                            case .saved: return site.title + "已保存"
                            case .invalid: return site.title + "登录无效，未更新"
                            case .stale: return site.title + "操作已过期，未更新"
                            case .unavailable: return site.title + "验证或写入失败，未更新"
                            }
                        }.joined(separator: "。")
                        preview = nil
                    }
                }.disabled(selected.isEmpty)
            }
        }
    }

    private func unlock() {
        let password = phrase, repeated = confirmation
        phrase = ""
        confirmation = ""
        perform {
            if state == .empty { try await accounts.create(passphrase: password, confirmation: repeated) }
            else { try await accounts.unlock(passphrase: password) }
        }
    }

    private func endCode() {
        code?.cancel()
        code = nil
        Task { await refresh() }
    }

    private func refresh() async {
        state = await accounts.lockState
        await session.refreshAccounts()
        if state == .unlocked {
            biliExpiry = await accounts.loginExpiry(.bilibili)
            biliSoon = await accounts.bilibiliNeedsSoonWarning()
            var newSources: [AccountSite: LoginSource] = [:]
            var newBrowsers: [AccountSite: String] = [:]
            var newRefreshes: [AccountSite: Date] = [:]
            var newSuspended: [AccountSite: Bool] = [:]
            for site in AccountSite.allCases {
                newSources[site] = await accounts.loginSource(site)
                newBrowsers[site] = await accounts.browserName(site)
                newRefreshes[site] = await accounts.lastBrowserRefresh(site)
                newSuspended[site] = await accounts.isBrowserRefreshSuspended(site)
            }
            sources = newSources
            browserNames = newBrowsers
            browserRefreshes = newRefreshes
            browserSuspended = newSuspended
        } else {
            biliExpiry = nil
            biliSoon = false
            sources.removeAll()
            browserNames.removeAll()
            browserRefreshes.removeAll()
            browserSuspended.removeAll()
        }
    }

    private func perform(_ operation: @escaping @MainActor () async throws -> Void) {
        guard !busy else { return }
        busy = true
        message = ""
        Task {
            do { try await operation() }
            catch VaultAccessError.invalidPassphrase { message = "口令至少需要 12 个字符，不能全是空格。" }
            catch VaultAccessError.confirmationMismatch { message = "两次输入的口令不一致。" }
            catch VaultAccessError.wrongPassphraseOrDamaged { message = "口令不正确或资料已损坏。原文件已保留。" }
            catch CredentialVaultError.clearFailed { message = "未能清除独立浏览器资料，请先关闭登录浏览器后重试清除。" }
            catch { message = "未完成，请检查资料目录和可用空间。" }
            await refresh()
            busy = false
        }
    }
}

private struct CodeView: View {
    @ObservedObject var code: LoginCode
    let close: () -> Void

    private var waitingHint: String {
        switch code.mode {
        case .tv:
            return "请用哔哩哔哩 App 扫码，手机端将显示登录「云视听小电视」（长效约 180 天）"
        case .web:
            return "请用哔哩哔哩 App 扫码确认网页登录（含浏览器指纹，支持后台自动续期）"
        }
    }

    var body: some View {
        VStack(spacing: 16) {
            if let image = code.image {
                Image(decorative: image, scale: 1)
                    .interpolation(.none).resizable().frame(width: 216, height: 216)
                    .padding(20).background(.white)
            }
            Group {
                switch code.phase {
                case .requesting: ProgressView("正在获取二维码…")
                case .requestFailed: Text("未能获取或显示二维码。请检查网络，再点「换一张」重试。")
                case .waiting: Text(waitingHint)
                case .scanned: Text("已扫码，请在手机上确认")
                case .expired: Text("二维码已过期，请换一张。")
                case .failed: Text("验证或保存未完成。请检查网络和权限，原登录已保留。")
                case .saved: Text("已保存登录。重新解析即可查看可选画质。")
                case .cancelled: Text("已取消")
                }
            }
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            HStack {
                Button(code.phase == .saved ? "返回账号" : "取消", action: close)
                if code.phase != .saved { Button("换一张") { code.start() } }
            }
        }.frame(maxWidth: .infinity)
    }
}
