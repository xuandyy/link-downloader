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

struct Spark: View {
    var body: some View {
        // 与 app/ui.py 的星芒一致，正下方留出下载箭头的位置。
        Canvas { context, size in
            let scale = min(size.width, size.height) / 80
            context.translateBy(x: size.width / 2, y: size.height / 2 - 2.5 * scale)
            context.scaleBy(x: scale, y: scale)
            let rays: [CGFloat] = [30, 21.4, 27, 20.6, 18.8, 0, 18, 27.4, 20.2, 28.8]
            for (i, length) in rays.enumerated() where length > 0 {
                var ray = context
                ray.rotate(by: .degrees(Double(i * 36 - 90)))
                var path = Path()
                path.addLines([.zero, CGPoint(x: length - 3.4, y: 0)])
                ray.stroke(path, with: .color(.brand), style: StrokeStyle(lineWidth: 7, lineCap: .round))
            }
            var arrow = Path(ellipseIn: CGRect(x: -9, y: -9, width: 18, height: 18))
            arrow.addLines([CGPoint(x: -4, y: 0), CGPoint(x: 4, y: 0), CGPoint(x: 4, y: 22),
                            CGPoint(x: 9, y: 22), CGPoint(x: 0, y: 34), CGPoint(x: -9, y: 22),
                            CGPoint(x: -4, y: 22)])
            context.fill(arrow, with: .color(.brand))
        }
        .accessibilityHidden(true)
    }
}

extension View {
    func cardSurface() -> some View {
        padding(14)
            .background(Color.surface, in: RoundedRectangle(cornerRadius: 16))
            .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(Color.line))
    }
}
