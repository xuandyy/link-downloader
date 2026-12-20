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
    var label: String {
        switch self {
        case .signedOut: return "未登录"
        case .pending: return "已保存，待验证"
        case .valid: return "登录有效"
        case .expired: return "登录已失效"
        case .unavailable: return "暂不可用，请稍后复查"
        case .clearFailed: return "本机有残留，已停用"
        @unknown default: return "无法记录撤销，重启前请重试清除"
        }
    }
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
    @State private var code: LoginCode?
    @State private var website: AccountSite?
    private var accounts: SiteAccounts { session.accounts }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Label("网站账号", systemImage: "person.crop.circle").font(.title2.bold())
                Spacer()
                if busy { ProgressView().controlSize(.small) }
                Button("完成") { dismiss() }.disabled(busy || code != nil)
            }
            if let code {
                CodeView(code: code) { endCode() }
            } else {
                content.disabled(busy)
            }
            if !message.isEmpty { Text(message).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
        }
        .padding(24).frame(width: 520)
        .task { await refresh() }
        .onDisappear { code?.cancel(); phrase = ""; confirmation = "" }
        .sheet(isPresented: Binding(get: { website != nil }, set: { if !$0 { website = nil } })) {
            if let website {
                SiteLoginView(accounts: accounts, site: website) { change in
                    self.website = nil
                    message = change == nil ? "已取消，原登录不变。" :
                        change == .saved ? "已保存，请查看当前状态。" : "未保存，请重试或手动导入。"
                    Task { await refresh() }
                }
            }
        }
        .alert("清除全部本机登录和专用口令？", isPresented: $reset) {
            Button("保留", role: .cancel) {}
            Button("清除并重设", role: .destructive) { perform { try await accounts.reset() } }
        } message: {
            Text("这会清除所有站点在本机的登录，无法恢复。任务、历史与成品会保留，原登录任务可能需要重新建立。")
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

    private func row(_ site: AccountSite) -> some View {
        let status = session.accountStates[site] ?? .signedOut
        return HStack {
            VStack(alignment: .leading, spacing: 4) {
                Text(site.title).font(.headline)
                Text(status.label).font(.callout).foregroundStyle(.secondary)
            }
            Spacer()
            if status != .signedOut && status != .clearFailed {
                Button("复查") {
                    perform {
                        let checked = await accounts.recheck(site)
                        if checked == .pending { message = "本站暂不支持在线核实，解析时按实际权限判断。" }
                    }
                }
            }
            if status != .clearFailed {
                if site == .bilibili {
                    Button("扫码登录") {
                        message = ""
                        let login = LoginCode(accounts: accounts)
                        code = login
                        login.start()
                    }
                } else if site == .douyin || site == .xiaohongshu {
                    Button("网页登录") { website = site }
                }
            }
            if status != .signedOut {
                Button(status == .clearFailed ? "重试清除" : "退出并清除") {
                    perform {
                        let result = await accounts.logout(site)
                        message = result == .signedOut ? "已清除本站本机登录。其他设备不受影响。" :
                            "本机清除未完成。请检查目录和可用空间，并在重启前重试。"
                    }
                }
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
            catch { message = "未完成，请检查资料目录和可用空间。" }
            await refresh()
            busy = false
        }
    }
}

private struct CodeView: View {
    @ObservedObject var code: LoginCode
    let close: () -> Void

    var body: some View {
        VStack(spacing: 16) {
            if let image = code.image {
                Image(decorative: image, scale: 1)
                    .interpolation(.none).resizable().frame(width: 216, height: 216)
                    .padding(20).background(.white)
            }
            switch code.phase {
            case .requesting: ProgressView("正在获取二维码…")
            case .waiting: Text("请用哔哩哔哩 App 扫码")
            case .scanned: Text("已扫码，请在手机上确认")
            case .expired: Text("二维码已过期，请换一张。")
            case .failed: Text("验证或保存未完成。请检查网络和权限，原登录已保留。")
            case .saved: Text("已保存登录。重新解析即可查看可选画质。")
            case .cancelled: Text("已取消")
            }
            HStack {
                Button(code.phase == .saved ? "返回账号" : "取消", action: close)
                if code.phase != .saved { Button("换一张") { code.start() } }
            }
        }.frame(maxWidth: .infinity)
    }
}
