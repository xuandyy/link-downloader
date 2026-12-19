// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "Media",
    platforms: [.macOS(.v13)],
    products: [
        .library(name: "MediaClient", targets: ["MediaClient"]),
        .executable(name: "media-cli", targets: ["MediaCLI"]),
        .executable(name: "live-window", targets: ["LiveWindow"]),
        .executable(name: "demo-window", targets: ["DemoWindow"])
    ],
    targets: [
        .target(name: "MediaClient"),
        .target(name: "LiveSession", dependencies: ["MediaClient"]),
        .testTarget(name: "LiveSessionTests", dependencies: ["LiveSession"]),
        .executableTarget(name: "MediaCLI", dependencies: ["MediaClient"]),
        .testTarget(name: "MediaClientTests", dependencies: ["MediaClient"]),
        .executableTarget(name: "LiveWindow", dependencies: ["LiveSession"]),
        .testTarget(name: "LiveWindowTests", dependencies: ["LiveWindow", "LiveSession"]),
        .executableTarget(name: "DemoWindow"),
        .testTarget(name: "DemoWindowTests", dependencies: ["DemoWindow"])
    ]
)
