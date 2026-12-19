import SwiftUI
import LiveSession

struct MediaCard: View {
    let card: ResultCard
    @ObservedObject var session: WindowSession

    private var formatLabel: String {
        card.item.formats.first { $0.formatId == card.formatID }?.label ?? "选择格式"
    }

    var body: some View {
        VStack(spacing: 12) {
            HStack(alignment: .top, spacing: 16) {
                Cover(data: card.cover)
                VStack(alignment: .leading, spacing: 7) {
                    Text(card.item.title).font(.system(size: 14, weight: .semibold))
                        .lineLimit(1).help(card.item.title)
                    HStack(spacing: 9) {
                        if let platform = card.item.platform {
                            HStack(spacing: 5) {
                                Circle().fill(Color.brand).frame(width: 6, height: 6)
                                Text(platform)
                            }
                            .padding(.horizontal, 8).frame(height: 22)
                            .overlay(Capsule().strokeBorder(Color.outline))
                        }
                        if let author = card.item.author { Text(author).help(author) }
                        if let duration = card.item.duration.flatMap(timeText) {
                            Label(duration, systemImage: "clock").monospacedDigit().fixedSize()
                        }
                    }
                    .lineLimit(1).font(.callout).foregroundColor(.detail)
                    Spacer(minLength: 4)
                    HStack(spacing: 12) {
                        if card.expired {
                            Label("选择已过期", systemImage: "clock.arrow.circlepath")
                                .foregroundColor(.hint)
                            Spacer()
                            Button("重新解析") { session.reparse(card) }
                                .buttonStyle(DownloadButtonStyle())
                                .disabled(session.parsing || !session.ready)
                        } else {
                            formats
                            Button { session.download(card) } label: {
                                Label("下载", systemImage: "arrow.down.to.line")
                            }
                            .buttonStyle(DownloadButtonStyle())
                            .disabled(!session.canDownload(card))
                            .accessibilityLabel("下载" + card.item.title)
                        }
                    }
                }
                .frame(maxWidth: .infinity, minHeight: 99, alignment: .topLeading)
            }
            ForEach(session.tasks.filter { $0.cardID == card.id }) { task in
                Divider()
                TaskRow(task: task, session: session, showTitle: false)
            }
        }
        .cardSurface()
    }

    private var formats: some View {
        Menu {
            Picker("选择格式", selection: Binding(
                get: { card.formatID }, set: { session.select(card, formatID: $0) }
            )) {
                ForEach(card.item.formats, id: \.formatId) { format in
                    Text(format.label).tag(format.formatId)
                }
            }
            .pickerStyle(.inline)
            .labelsHidden()
        } label: {
            HStack(spacing: 8) {
                Text(formatLabel).lineLimit(1)
                Spacer(minLength: 0)
                Image(systemName: "chevron.down").font(.system(size: 11, weight: .medium))
                    .foregroundColor(.hint)
            }
            .padding(.horizontal, 10).frame(height: 32)
            .overlay(RoundedRectangle(cornerRadius: 7).strokeBorder(Color.outline))
            .contentShape(Rectangle())
        }
        .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden)
        .accessibilityLabel("为" + card.item.title + "选择格式")
        .help(formatLabel)
    }
}
