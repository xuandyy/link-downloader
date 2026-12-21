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

    init(accounts: SiteAccounts, site: AccountSite, done: @escaping (AccountChange?) -> Void) {
        _login = StateObject(wrappedValue: WebLogin(accounts: accounts, site: site))
        title = site == .douyin ? "抖音" : site == .xiaohongshu ? "小红书" : "网站"
        self.done = done
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("登录\(title)").font(.title2.weight(.semibold))
                Spacer()
                if login.state == .ready, let host = login.host {
                    Label(host, systemImage: "lock").foregroundStyle(.secondary)
                }
            }
            Text("请在网站内完成验证，再点「确认保存」。关闭窗口将清除本次临时网页资料。")
                .foregroundStyle(.secondary)
            Divider()
            Group {
                if login.state == .restricted {
                    Text("已阻止登录主页跳到其他站点或打开不支持的内容。未保存本次登录，可继续匿名下载。")
                } else if case .httpError(let status) = login.state {
                    Text("网站返回 HTTP \(status)，未能打开登录页面。未保存本次登录，请稍后再试。")
                } else if login.state == .loadFailed {
                    Text("登录页面未能载入。请检查网络或稍后再试。未保存本次登录，原登录不变。")
                } else if login.state == .unavailable {
                    Text("当前无法安全保存此站登录。请先匿名使用。")
                } else if let page = login.page {
                    LoginPage(page: page).disabled(login.state == .verifying)
                } else {
                    ProgressView()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            Divider()
            HStack {
                if login.state == .loading || login.state == .verifying {
                    ProgressView().controlSize(.small)
                    Text(login.state == .loading ? "正在打开网站…" : "正在验证登录…")
                } else if needsLogin && login.state == .ready {
                    Text("尚未检测到登录。请完成网站验证后再次确认保存。")
                }
                Spacer()
                Button("取消") { cancel() }.keyboardShortcut(.cancelAction)
                Button("确认保存") {
                    guard login.state == .ready, !confirming, !finished else { return }
                    needsLogin = false
                    confirming = true
                    Task {
                        let result = await login.confirm()
                        guard !finished else { return }
                        if result == .invalid && login.state == .ready {
                            needsLogin = true
                            confirming = false
                            return
                        }
                        finished = true
                        done(result)
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(login.state != .ready || finished || confirming)
            }
        }
        .padding(20)
        .frame(minWidth: 640, idealWidth: 780, minHeight: 500, idealHeight: 620)
        .task { await login.start() }
        .onDisappear { cancel() }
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

private struct LoginPage: NSViewRepresentable {
    let page: NSView
    func makeNSView(context: Context) -> NSView { page }
    func updateNSView(_ nsView: NSView, context: Context) {}
}
