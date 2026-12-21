import LiveSession
import SwiftUI

@MainActor
struct SiteLoginView: View {
    @StateObject private var login: WebLogin
    @State private var finished = false
    @State private var confirming = false
    @State private var needsLogin = false
    private let title: String
    private let done: (AccountChange?) -> Void

    init(login: WebLogin, site: AccountSite, done: @escaping (AccountChange?) -> Void) {
        _login = StateObject(wrappedValue: login)
        title = site.title
        self.done = done
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("使用 \(login.browserName) 登录\(title)")
                .font(.title2.weight(.semibold))
            Text("将使用本应用专属的独立配置目录打开 \(login.browserName)，不影响你日常浏览器账号。登录完成后直接关闭该浏览器窗口，或点击下方「我已登录，读取保存」。")
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            Divider()
            statusContent
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.vertical, 6)
            Divider()
            footerButtons
        }
        .padding(22)
        .frame(width: 480)
        .task { await login.start() }
        .onChange(of: login.outcome) { change in
            guard let change, !finished else { return }
            if change == .saved {
                finished = true
                done(.saved)
            } else if change == .invalid && login.state == .waitingForBrowser {
                needsLogin = true
                confirming = false
            } else {
                confirming = false
            }
        }
        .onDisappear { cancel() }
    }

    @ViewBuilder private var statusContent: some View {
        switch login.state {
        case .initial, .launching:
            HStack(spacing: 10) {
                ProgressView().controlSize(.small)
                Text("正在启动独立浏览器…")
            }
        case .waitingForBrowser:
            VStack(alignment: .leading, spacing: 8) {
                Label("请在打开的 \(login.browserName) 窗口中完成登录…", systemImage: "globe")
                    .font(.headline)
                if needsLogin || !login.detail.isEmpty {
                    Text(login.detail.isEmpty ? "尚未检测到有效登录。请点「重新打开」继续登录，或改用手动导入。" : login.detail)
                        .foregroundStyle(.orange)
                        .font(.callout)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        case .extracting, .verifying:
            HStack(spacing: 10) {
                ProgressView().controlSize(.small)
                Text("正在读取并核实登录信息…")
            }
        case .browserNotFound:
            VStack(alignment: .leading, spacing: 6) {
                Label("未找到可用浏览器", systemImage: "exclamationmark.triangle")
                    .font(.headline)
                    .foregroundStyle(.orange)
                Text("未检测到 Chrome（或 Edge / Brave）浏览器。请先安装 Google Chrome，或返回使用「导入 Cookie 文件…」。")
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        case .failed:
            VStack(alignment: .leading, spacing: 6) {
                Label("登录未完成", systemImage: "exclamationmark.circle")
                    .font(.headline)
                    .foregroundStyle(.orange)
                Text(login.detail.isEmpty ? "未能完成登录，请重试或改用手动导入。" : login.detail)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        case .closed:
            Text("正在关闭…").foregroundStyle(.secondary)
        }
    }

    @ViewBuilder private var footerButtons: some View {
        HStack {
            if login.state == .waitingForBrowser || login.state == .failed {
                Button("重新打开") {
                    needsLogin = false
                    confirming = false
                    Task { await login.reopen() }
                }
                .disabled(confirming || finished)
            }
            Spacer()
            Button(login.state == .browserNotFound || login.state == .failed ? "关闭" : "取消") {
                cancel()
            }
            .keyboardShortcut(.cancelAction)
            if login.state == .waitingForBrowser {
                Button("我已登录，读取保存") {
                    guard login.state == .waitingForBrowser, !confirming, !finished else { return }
                    needsLogin = false
                    confirming = true
                    Task {
                        let result = await login.confirm()
                        guard !finished else { return }
                        if result == .invalid && login.state == .waitingForBrowser {
                            needsLogin = true
                            confirming = false
                            return
                        }
                        if result == .saved {
                            finished = true
                            done(.saved)
                            return
                        }
                        confirming = false
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(confirming || finished)
            }
        }
    }

    private func cancel() {
        guard !finished else { return }
        finished = true
        Task {
            await login.cancel()
            done(nil)
        }
    }
}
