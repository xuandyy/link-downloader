import AppKit
import SwiftUI

private struct DemoRoot: View {
    @State private var demo: Demo = {
        var sample = Demo()
        sample.parse(pair: true)
        sample.choose(.fullHD, for: 0)
        sample.choose(.hd, for: 1)
        return sample
    }()

    var body: some View {
        WindowView(demo: $demo)
            .frame(minWidth: 960, minHeight: 650)
            .task(id: demo.hasActive) {
                while demo.hasActive {
                    do { try await Task.sleep(for: .milliseconds(500)) }
                    catch { return }
                    demo.tick()
                }
            }
    }
}

@main
@MainActor
struct DemoApp: App {
    @NSApplicationDelegateAdaptor(Delegate.self) private var delegate

    var body: some Scene {
        Window("链接解析下载器 · 模拟模式（不联网，不生成文件）", id: "demo") {
            DemoRoot()
        }
        .defaultSize(width: 1120, height: 780)
        .windowResizability(.contentMinSize)
    }

    final class Delegate: NSObject, NSApplicationDelegate {
        func applicationDidFinishLaunching(_ notification: Notification) {
            NSApp.setActivationPolicy(.regular)
            NSApp.activate(ignoringOtherApps: true)
        }

        func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
            true
        }
    }
}
