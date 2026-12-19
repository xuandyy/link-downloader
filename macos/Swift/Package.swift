// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "Media",
    platforms: [.macOS(.v13)],
    products: [
        .library(name: "MediaClient", targets: ["MediaClient"]),
        .executable(name: "media-cli", targets: ["MediaCLI"])
    ],
    targets: [
        .target(name: "MediaClient"),
        .executableTarget(name: "MediaCLI", dependencies: ["MediaClient"]),
        .testTarget(name: "MediaClientTests", dependencies: ["MediaClient"])
    ]
)
