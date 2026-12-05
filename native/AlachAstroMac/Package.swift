// swift-tools-version: 6.0
// Prototype SwiftUI shell for AlachAstroSoft (macOS 26, Liquid Glass).
// Builds with the Command Line Tools alone: `swift build -c release`.
import PackageDescription

let package = Package(
    name: "AlachAstroMac",
    platforms: [.macOS("26.0")],
    targets: [
        .target(name: "CZWO", path: "Sources/CZWO"),
        .target(name: "CToupcam", path: "Sources/CToupcam"),
        .target(name: "CPlayerOne", path: "Sources/CPlayerOne"),
        .target(name: "CQHY", path: "Sources/CQHY"),
        .target(name: "CSVBony", path: "Sources/CSVBony"),
        .executableTarget(name: "AlachAstroMac", dependencies: ["CZWO", "CToupcam", "CPlayerOne", "CQHY", "CSVBony"],
                          path: "Sources/AlachAstroMac")
    ]
)
