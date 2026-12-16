// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "Skyfall",
    platforms: [.macOS(.v14)],
    targets: [
        // The app: screen capture, input, HUD and the connection to the engine.
        .executableTarget(name: "Skyfall", path: "Sources/Skyfall"),
        // Prints toolchain and permission status; useful when a grant goes missing.
        .executableTarget(name: "SkyfallProbe", path: "Sources/SkyfallProbe"),
    ],
    swiftLanguageModes: [.v5]
)
