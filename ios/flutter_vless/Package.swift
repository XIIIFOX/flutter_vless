// swift-tools-version: 5.9

import PackageDescription
import Foundation

let xrayReleaseTag = "xray-ios-v26.11.9-r1"
let xrayChecksum = "d4c700415f3f61de9b7c6fa83cf5df10b48253eb36a5e6e16f09510a9829a837"
let packageDirectory = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let xrayPackageLocalPath = "XRay.xcframework"
let xrayRepoLocalPath = "../XRay.xcframework"
let xrayPackageLocalAbsolutePath = packageDirectory.appendingPathComponent(xrayPackageLocalPath).path
let xrayRepoLocalAbsolutePath = packageDirectory.appendingPathComponent(xrayRepoLocalPath).standardized.path
let xrayEnv = ProcessInfo.processInfo.environment
let xrayBinaryURL = xrayEnv["FLUTTER_VLESS_XRAY_URL"] ?? "https://github.com/XIIIFOX/flutter_vless/releases/download/\(xrayReleaseTag)/XRay.xcframework.zip"
let xrayBinaryChecksum = xrayEnv["FLUTTER_VLESS_XRAY_CHECKSUM"] ?? xrayChecksum
let xrayBinaryTarget: Target

if FileManager.default.fileExists(atPath: xrayPackageLocalAbsolutePath) {
    xrayBinaryTarget = .binaryTarget(name: "XRay", path: xrayPackageLocalPath)
} else if FileManager.default.fileExists(atPath: xrayRepoLocalAbsolutePath) {
    xrayBinaryTarget = .binaryTarget(name: "XRay", path: xrayRepoLocalPath)
} else {
    xrayBinaryTarget = .binaryTarget(name: "XRay", url: xrayBinaryURL, checksum: xrayBinaryChecksum)
}

let package = Package(
    name: "flutter_vless",
    platforms: [
        .iOS("15.0")
    ],
    products: [
        .library(name: "flutter-vless-controls", targets: ["flutter_vless_privacy"]),
        .library(name: "flutter-vless", targets: ["flutter_vless"]),
        .library(name: "flutter-vless-tunnel-support", targets: ["flutter_vless_tunnel_support"])
    ],
    dependencies: [
        .package(name: "FlutterFramework", path: "../FlutterFramework")
    ],
    targets: [
        .binaryTarget(name: "HevSocks5Tunnel", path: "Vendor/HevSocks5Tunnel.xcframework"),
        .target(
            name: "Tun2SocksKitC",
            path: "Vendor/Tun2SocksKit/Sources/Tun2SocksKitC",
            publicHeadersPath: "."
        ),
        .target(
            name: "Tun2SocksKit",
            dependencies: ["HevSocks5Tunnel", "Tun2SocksKitC"],
            path: "Vendor/Tun2SocksKit/Sources/Tun2SocksKit"
        ),
        .target(name: "flutter_vless_core_compat", publicHeadersPath: "include"),
        .target(
            name: "flutter_vless",
            dependencies: [
                .product(name: "FlutterFramework", package: "FlutterFramework"),
                "flutter_vless_privacy",
                "flutter_vless_core_compat",
                "XRay"
            ],
            linkerSettings: [
                .linkedLibrary("resolv")
            ]
        ),
        .target(
            name: "flutter_vless_privacy",
            linkerSettings: [.linkedFramework("Security")]
        ),
        .target(
            name: "flutter_vless_tunnel_support",
            dependencies: [
                "flutter_vless_privacy",
                "flutter_vless_core_compat",
                "XRay",
                "HevSocks5Tunnel",
                "Tun2SocksKit"
            ],
            linkerSettings: [
                .linkedLibrary("resolv")
            ]
        ),
        xrayBinaryTarget,
        .testTarget(
            name: "flutter_vless_tunnel_supportTests",
            dependencies: ["flutter_vless_tunnel_support"]
        )
    ]
)
