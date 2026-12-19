import SwiftUI
import ImageIO

func thumbnail(_ data: Data) -> CGImage? {
    guard let source = CGImageSourceCreateWithData(data as CFData, nil),
          CGImageSourceGetStatus(source) == .statusComplete else { return nil }
    let options: [CFString: Any] = [
        kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceCreateThumbnailWithTransform: true,
        kCGImageSourceShouldCacheImmediately: true,
        kCGImageSourceThumbnailMaxPixelSize: 352
    ]
    return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
}

struct Cover: View {
    let data: Data?
    @State private var image: CGImage?

    var body: some View {
        ZStack {
            Color(0xf3f3f0, 0x242424)
            if let image {
                Image(decorative: image, scale: 2).resizable().scaledToFill()
            } else {
                Image(systemName: "film").font(.system(size: 26)).foregroundColor(.hint)
            }
        }
        .frame(width: 176, height: 99)
        .clipShape(RoundedRectangle(cornerRadius: 10))
        .accessibilityHidden(true)
        .task(id: data) {
            guard let data else { image = nil; return }
            let decoded = await Task.detached(priority: .utility) { thumbnail(data) }.value
            if !Task.isCancelled { image = decoded }
        }
    }
}
