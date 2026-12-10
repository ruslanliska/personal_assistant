// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "BrainCopilotHUD",
    platforms: [
        .macOS(.v14)
    ],
    products: [
        .executable(name: "BrainCopilotHUD", targets: ["BrainCopilotHUD"])
    ],
    targets: [
        .executableTarget(
            name: "BrainCopilotHUD",
            path: "Sources",
            linkerSettings: [
                .linkedFramework("AppKit"),
                .linkedFramework("SwiftUI"),
                .linkedFramework("ScreenCaptureKit"),
                .linkedFramework("AVFoundation"),
                .linkedFramework("CoreMedia"),
                .linkedFramework("CoreVideo"),
                .linkedFramework("CoreImage"),
                .linkedFramework("Vision"),
                .linkedFramework("Carbon")
            ]
        )
    ]
)
