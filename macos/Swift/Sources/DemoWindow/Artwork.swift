import SwiftUI

private func ink(_ rgb: Int) -> Color {
    Color(red: Double(rgb >> 16) / 255, green: Double(rgb >> 8 & 255) / 255, blue: Double(rgb & 255) / 255)
}

struct DemoLogo: View {
    var body: some View {
        // 沿用 app/ui.py 的静态星芒比例与箭头位置。
        Canvas { context, size in
            let scale = min(size.width, size.height) / 80
            context.translateBy(x: size.width / 2, y: size.height / 2 - 2.5 * scale)
            context.scaleBy(x: scale, y: scale)
            let orange = 0xd97757
            let rays: [CGFloat] = [30, 21.4, 27, 20.6, 18.8, 0, 18, 27.4, 20.2, 28.8]
            for (i, length) in rays.enumerated() where length > 0 {
                var ray = context
                ray.rotate(by: .degrees(Double(i * 36 - 90)))
                let end = length - 3.4
                ray.shape(orange, (0, -4.6), (end, -3.4), (end, 3.4), (0, 4.6))
                ray.disc(orange, end, 0, 3.4)
            }
            context.disc(orange, 0, 0, 9.4)
            context.box(orange, -4, 0, 8, 24.2)
            context.shape(orange, (-8, 22.2), (8, 22.2), (8, 25), (0, 33.5), (-8, 25))
        }
        .frame(width: 20, height: 20)
        .accessibilityHidden(true)
    }
}

struct DemoCover: View {
    let id: Int

    var body: some View {
        // 按「电脑版界面预览」两张样例的构图绘制，缩放时保持同一坐标系。
        Canvas { context, size in
            context.scaleBy(x: size.width / 264, y: size.height / 148)
            if id == 0 { context.mountain() } else { context.tram() }
        }
        .accessibilityHidden(true)
    }
}

private extension GraphicsContext {
    func mountain() {
        wash([0x397fb8, 0x9ddde5, 0xffe4c3], 0, 58)
        let sun = CGPoint(x: 201, y: 40)
        fill(Path(CGRect(x: 0, y: 0, width: 264, height: 76)), with: .radialGradient(
            Gradient(colors: [ink(0xffdb9b), ink(0xffdfad).opacity(0)]), center: sun, startRadius: 18, endRadius: 70))
        disc(0xfff6d5, 201, 40, 17)
        shape(0xfff1dc, (12, 30), (28, 27), (38, 29), (50, 27), (86, 29), (44, 31))
        for (x, y): (CGFloat, CGFloat) in [(68, 23), (81, 17), (90, 22)] {
            shape(0x285778, (x - 4, y), (x, y + 2), (x + 4, y - 1), (x, y + 3.5))
        }
        shape(0x5482aa, (0, 47), (21, 60), (37, 48), (48, 47), (60, 39), (70, 50),
              (82, 48), (101, 62), (144, 19), (190, 63), (206, 56), (214, 64), (264, 34), (264, 89), (0, 89))
        shape(0xffdfc4, (21, 60), (37, 48), (48, 47), (60, 39), (70, 50), (82, 48), (91, 56),
              (70, 54), (65, 47), (62, 56), (55, 50), (41, 62), (44, 53))
        shape(0x305483, (101, 62), (144, 19), (180, 60), (146, 50), (125, 57))
        shape(0xe0f5ff, (117, 57), (144, 19), (160, 34), (177, 58), (149, 36),
              (152, 45), (143, 33), (129, 47), (125, 59), (125, 51))
        shape(0xffb790, (144, 19), (152, 29), (160, 32), (167, 44), (155, 38), (159, 44), (146, 32))
        shape(0xffdfc4, (214, 64), (264, 34), (264, 42), (249, 54), (235, 52), (224, 63), (227, 57))
        wash([0x9ccdd3, 0x277785, 0x103f59], 73, 148)
        shape(0x478493, (0, 67), (79, 83), (109, 77), (189, 89), (0, 89))
        shape(0x195368, (0, 57), (49, 82), (85, 91), (0, 95))
        shape(0x195368, (188, 90), (231, 86), (264, 61), (264, 95))
        shape(0x5096a4, (68, 101), (170, 111), (144, 128))
        glints(91, 0xd8f7e7)
        for i in stride(from: 0, through: 264, by: 3) where i < 62 || i > 245 {
            let x = CGFloat(i)
            let y = CGFloat(65 + min(i, 264 - i) + i * 17 % 23)
            shape(0x0a354b, (x - 7, 148), (x - 6, y + 28), (x - 3, y + 28), (x - 4, y + 17),
                  (x - 2, y + 17), (x, y), (x + 3, y + 19), (x + 2, y + 19), (x + 6, 148))
        }
        disc(0x133147, 164, 103, 2)
        box(0xe76e39, 161, 105, 6, 4)
        shape(0xffd574, (151, 107), (177, 107), (174, 111), (155, 112))
        line(0x183247, (166, 104), (171, 112))
    }

    func tram() {
        let dark = 0x30233e
        wash([0x605895, 0xf58475, 0xffd485], 0, 84)
        disc(0xfff5cb, 69, 64, 21)
        shape(0xad727d, (0, 84), (50, 76), (69, 79), (102, 74), (264, 82), (264, 92), (0, 92))
        wash([0xffb074, 0xce736e, 0x58426c], 85, 148)
        glints(86, 0xffe3b4)
        shape(0x493451, (0, 141), (147, 92), (264, 81), (264, 148), (0, 148))
        for y: CGFloat in [121, 131] { line(dark, (0, y), (131, 91 + (y - 121) / 2), 1.5) }
        for x: CGFloat in [20, 52, 80, 99] { box(dark, x, 115 - x / 4, 2, 24 - x / 9) }
        for x: CGFloat in [234, 249, 258] {
            box(0x493451, x, 40, 11, 60)
            for y: CGFloat in [44, 53, 62, 80] { box(0xf39169, x + 2, y, 3, 3) }
        }
        for y in [108, 113, 119, 126, 133, 142] {
            box(0x885462, CGFloat(148 - (y - 92) * 2), CGFloat(y), 176, 2)
        }
        for x: CGFloat in [48, 169, 259] {
            line(0xffcc84, (161, 89), (x, 148))
            line(dark, (162, 89), (x + 3, 148), 2)
        }
        for (x, y): (CGFloat, CGFloat) in [(14, 10), (109, 40), (124, 51), (244, 0)] {
            box(dark, x - 1.5, y, 3, 134 - y - min(x, 135) / 4)
            box(dark, x - 10, y + 7, 20, 2)
        }
        for (start, end, sag): (CGFloat, CGFloat, CGFloat) in [(3, 130, 78), (26, 89, 29), (91, 22, 26), (16, -23, 36)] {
            var wire = Path()
            wire.move(to: CGPoint(x: 0, y: start))
            wire.addQuadCurve(to: CGPoint(x: 264, y: end), control: CGPoint(x: 107, y: sag))
            stroke(wire, with: .color(ink(dark)), lineWidth: 1)
        }
        shape(dark, (174, 27), (187, 16), (204, 27), (190, 37))
        shape(0xe67c78, (177, 27), (187, 18), (201, 27), (190, 35))
        box(dark, 166, 35, 30, 9)
        shape(0xb94139, (122, 79), (161, 40), (161, 112), (122, 98))
        shape(0xffd38a, (122, 81), (158, 45), (158, 94), (122, 91))
        for x: CGFloat in [125, 130, 136, 144] {
            shape(dark, (x, 89), (x + 2, 203 - x), (x + 5, 200 - x), (x + 5, 89))
        }
        box(dark, 160, 111, 54, 15)
        box(dark, 153, 40, 71, 78, 9)
        box(0xffde95, 155, 42, 67, 72, 7)
        box(0xdf5339, 155, 87, 67, 27, 6)
        box(0xa83932, 180, 99, 17, 2)
        box(0xa83932, 180, 103, 17, 1)
        box(dark, 169, 45, 38, 7, 2)
        box(0xffbf67, 176, 48, 24, 2)
        for x: CGFloat in [158, 191] {
            box(dark, x, 53, 29, 31, 3)
            wash([0x403458, 0x80627c, 0xff9c69], 55, 82, x: x + 2, width: 25)
            line(dark, (x, 60), (x + 29, 60))
            line(dark, (x + 11, 74), (x + 20, 83))
            disc(0xea7941, x + 14, 99, 8)
            disc(0xffda7a, x + 14, 99, 4)
        }
    }

    func glints(_ y: Int, _ rgb: Int) {
        for i in 0..<130 {
            let x = CGFloat((i * 79) % 264)
            let row = CGFloat(y + i * i % (149 - y))
            let rect = CGRect(x: x, y: row, width: CGFloat(3 + i % 16), height: 0.8)
            fill(Path(rect), with: .color(ink(rgb).opacity(0.35)))
        }
    }

    func wash(_ colors: [Int], _ top: CGFloat, _ bottom: CGFloat, x: CGFloat = 0, width: CGFloat = 264) {
        let rect = CGRect(x: x, y: top, width: width, height: bottom - top)
        fill(Path(rect), with: .linearGradient(Gradient(colors: colors.map(ink)),
             startPoint: CGPoint(x: x, y: top), endPoint: CGPoint(x: x, y: bottom)))
    }

    func shape(_ color: Int, _ points: (CGFloat, CGFloat)...) {
        var path = Path()
        path.addLines(points.map { CGPoint(x: $0.0, y: $0.1) })
        fill(path, with: .color(ink(color)))
    }

    func box(_ color: Int, _ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, _ radius: CGFloat = 0) {
        fill(Path(roundedRect: CGRect(x: x, y: y, width: w, height: h), cornerRadius: radius), with: .color(ink(color)))
    }

    func disc(_ color: Int, _ x: CGFloat, _ y: CGFloat, _ radius: CGFloat) {
        box(color, x - radius, y - radius, 2 * radius, 2 * radius, radius)
    }

    func line(_ color: Int, _ a: (CGFloat, CGFloat), _ b: (CGFloat, CGFloat), _ width: CGFloat = 1) {
        var path = Path()
        path.addLines([CGPoint(x: a.0, y: a.1), CGPoint(x: b.0, y: b.1)])
        stroke(path, with: .color(ink(color)), lineWidth: width)
    }
}
