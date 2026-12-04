// swift-tools-version: 5.9

import PackageDescription
import Foundation

let xrayReleaseTag = "xray-macos-v26.11.9-r1"
let xrayChecksum = "3a9c5b3c18a9706539d44c74cc176ba6232f663cf662d1cf2ce13ac40f3096c7"
let packageDirectory = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let xrayPackageLocalPath = "XRay.xcframework"
let xrayRepoLocalPath = "../XRay.xcframework"
let xrayPackageLocalAbsolutePath = packageDirectory.appendingPathComponent(xrayPackageLocalPath).path
let xrayRepoLocalAbsolutePath = packageDirectory.appendingPathComponent(xrayRepoLocalPath).standardized.path
let xrayEnv = ProcessInfo.processInfo.environment
let xrayBinaryURL = xrayEnv["FLUTTER_VLESS_MACOS_FRAMEWORK_URL"] ?? "https://github.com/XIIIFOX/flutter_vless/releases/download/\(xrayReleaseTag)/XRay.xcframework.zip"
let xrayBinaryChecksum = xrayEnv["FLUTTER_VLESS_MACOS_FRAMEWORK_SHA256"] ?? xrayChecksum
let xrayBinaryTarget: Target

if FileManager.default.fileExists(atPath: xrayPackageLocalAbsolutePath) {
    xrayBinaryTarget = .binaryTarget(name: "XRay", path: xrayPackageLocalPath)
} else if FileManager.default.fileExists(atPath: xrayRepoLocalAbsolutePath) {
    xrayBinaryTarget = .binaryTarget(name: "XRay", path: xrayRepoLocalPath)
} else {
    xrayBinaryTarget = .binaryTarget(name: "XRay", url: xrayBinaryURL, checksum: xrayBinaryChecksum)
}

let hardenedHEV = xrayEnv["FLUTTER_VLESS_MACOS_HARDENED_HEV"] ?? "0"
let packetMailbox = xrayEnv["FLUTTER_VLESS_MACOS_PACKET_MAILBOX"] == "1"
guard hardenedHEV == "0" || hardenedHEV == "1" else {
    fatalError("FLUTTER_VLESS_MACOS_HARDENED_HEV must be 0 or 1")
}
guard !packetMailbox || hardenedHEV == "1" else {
    fatalError("FLUTTER_VLESS_MACOS_PACKET_MAILBOX=1 requires the hardened HEV built with the same flag")
}
let candidateHEVPath = "CandidateHEV/HevSocks5Tunnel.xcframework"
let hevPackages: [Package.Dependency]
let hevDependencies: [Target.Dependency]
let hevTargets: [Target]
let hevSwiftSettings: [SwiftSetting]
if hardenedHEV == "1" {
    let candidateInfo = packageDirectory.appendingPathComponent(candidateHEVPath + "/Info.plist")
    guard FileManager.default.fileExists(atPath: candidateInfo.path) else {
        fatalError("FLUTTER_VLESS_MACOS_HARDENED_HEV=1 requires \(candidateHEVPath) built with the MTU capability")
    }
    hevPackages = []
    hevDependencies = [.target(name: "HevSocks5Tunnel")]
    hevTargets = [.binaryTarget(name: "HevSocks5Tunnel", path: candidateHEVPath)]
    hevSwiftSettings = [.define("FLUTTER_VLESS_MACOS_HARDENED_HEV")]
        + (packetMailbox ? [.define("FLUTTER_VLESS_MACOS_PACKET_MAILBOX")] : [])
} else {
    hevPackages = [.package(url: "https://github.com/EbrahimTahernejad/Tun2SocksKit", exact: "5.15.0")]
    hevDependencies = [.product(name: "Tun2SocksKit", package: "Tun2SocksKit")]
    hevTargets = []
    hevSwiftSettings = []
}

let desktopXrayPolicy = xrayEnv["FLUTTER_VLESS_MACOS_DESKTOP_XRAY_POLICY"] == "1"
var desktopXraySettings: [SwiftSetting] = desktopXrayPolicy ? [.define("FLUTTER_VLESS_MACOS_DESKTOP_XRAY_POLICY")] : []
if xrayEnv["FLUTTER_VLESS_MACOS_DESKTOP_XRAY_METRICS"] == "1" {
    desktopXraySettings.append(.define("FLUTTER_VLESS_MACOS_DESKTOP_XRAY_METRICS"))
}

let package = Package(
    name: "flutter_vless_macos",
    platforms: [
        .macOS(.v13)
    ],
    products: [
        .library(name: "flutter-vless-controls", targets: ["flutter_vless_macos_privacy"]),
        .library(name: "flutter-vless-macos", targets: ["flutter_vless_macos"]),
        .library(name: "flutter-vless-macos-tunnel-support", targets: ["flutter_vless_macos_tunnel_support"])
    ],
    dependencies: hevPackages,
    targets: [
        .target(name: "flutter_vless_macos_core_compat", publicHeadersPath: "include"),
        .target(
            name: "flutter_vless_macos",
            dependencies: [
                "XRay",
                "CXRay",
                "flutter_vless_macos_privacy",
                "flutter_vless_macos_core_compat"
            ],
            linkerSettings: [
                .linkedLibrary("resolv")
            ]
        ),
        .target(
            name: "flutter_vless_macos_tunnel_support",
            dependencies: [
                "XRay",
                "CXRay",
                "flutter_vless_macos_privacy",
                "flutter_vless_macos_core_compat"
            ] + hevDependencies,
            swiftSettings: hevSwiftSettings + desktopXraySettings,
            linkerSettings: [
                .linkedLibrary("resolv")
            ]
        ),
        .target(name: "flutter_vless_macos_privacy", linkerSettings: [.linkedFramework("Security")]),
        .target(
            name: "CXRay",
            dependencies: ["XRay"],
            publicHeadersPath: "include"
        ),
        .testTarget(
            name: "flutter_vless_macos_tunnel_supportTests",
            dependencies: ["flutter_vless_macos_tunnel_support"]
        ),
        xrayBinaryTarget
    ] + hevTargets
)
