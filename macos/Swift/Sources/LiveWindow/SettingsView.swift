import SwiftUI
import LiveSession

struct SettingsView: View {
    @ObservedObject var session: WindowSession
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            Text("下载设置").font(.title2.bold())
            if session.ready {
                GroupBox {
                    VStack(alignment: .leading, spacing: 12) {
                        Label("默认保存位置", systemImage: "folder").font(.headline)
                        Text(session.directory.path).textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                        HStack {
                            Button("选择目录…") { chooseFolder(session.changeDirectory) }
                            Button("还原默认位置", action: session.resetDirectory)
                                .disabled(session.usesDefaultDirectory)
                            Spacer()
                        }
                    }.padding(10)
                }.disabled(session.savingSettings)
                Picker("默认文件名", selection: Binding(get: { session.includesQuality },
                                                       set: session.useQualityInName)) {
                    Text("标题 [清晰度]").tag(true)
                    Text("标题").tag(false)
                }.pickerStyle(.segmented).disabled(session.savingSettings)
                Text("设置仅影响新任务。更改后，原文件和已提交的任务仍留在原位置。")
                    .foregroundColor(.secondary)
            }
            HStack {
                if session.savingSettings || !session.ready && !session.disconnected {
                    ProgressView().controlSize(.small)
                }
                Text(session.ready ? session.settingsMessage : session.notice)
                Spacer()
                Button("完成") { dismiss() }.keyboardShortcut(.defaultAction)
                    .disabled(session.savingSettings)
            }
        }
        .padding(24).frame(width: 480)
    }
}
